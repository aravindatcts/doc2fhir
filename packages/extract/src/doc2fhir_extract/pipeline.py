"""PDF -> FindingsDocument (findings.json).

Channels:
- rules (always): deterministic, grounded by construction.
- llm (optional): MedGemma via LangExtract, strictly grounded, then compared with the rules (reconcile.py).
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from doc2fhir_contracts import (
    Channel,
    Experiencer,
    Extractor,
    Finding,
    FindingKind,
    FindingsDocument,
    FindingStatus,
    Issue,
    Polarity,
    Severity,
    Stage,
)

from doc2fhir_extract import __version__, rules
from doc2fhir_extract.context import lines
from doc2fhir_extract.dates import process_service_dates
from doc2fhir_extract.llm import LLMConfig, PageExtractor, ground_raw_extractions
from doc2fhir_extract.llm_report import finding_lines, page_summary
from doc2fhir_extract.ocr import DEFAULT_OCR_DPI, PageOcrCallable, PageOcrResult
from doc2fhir_extract.pdf import PageText, Word, load_pdf
from doc2fhir_extract.pdfium_lock import PDFIUM_LOCK
from doc2fhir_extract.progress import Progress, format_duration, no_progress
from doc2fhir_extract.reconcile import reconcile_page


def rules_coverage(page: PageText, findings: list[Finding]) -> float:
    """Share of the page's non-empty lines that contain at least one rules finding."""
    page_lines = [ln for ln in lines(page) if ln.text.strip()]
    if not page_lines:
        return 0.0
    starts = [f.citations[0].char_start for f in findings]
    covered = sum(1 for ln in page_lines if any(ln.start <= s < ln.end for s in starts))
    return covered / len(page_lines)


def _call_log(llm: PageExtractor) -> list[Any]:
    """Per-call records (CallStat) of an extractor that keeps them, like LangExtractRunner; else empty."""
    calls = getattr(llm, "calls", None)
    return list(calls) if isinstance(calls, list) else []


def _info(code: str, message: str, page: int | None = None, severity: Severity = Severity.INFO) -> Issue:
    return Issue(severity=severity, stage=Stage.EXTRACT, code=code, message=message, page=page)


def polarity_conflicts(findings: list[Finding]) -> list[Issue]:
    """One WARNING per negated diagnosis whose code is also affirmed elsewhere in the same document.

    Both findings are kept as they are; the issue names them so a reviewer can decide."""

    def patient_dx(f: Finding, polarity: Polarity) -> bool:
        return (
            f.kind is FindingKind.DIAGNOSIS
            and f.code is not None
            and f.experiencer is Experiencer.PATIENT
            and f.polarity is polarity
        )

    affirmed: dict[str, list[str]] = {}
    for f in findings:
        if patient_dx(f, Polarity.AFFIRMED) and f.code:
            affirmed.setdefault(f.code.code, []).append(f.finding_id)
    issues: list[Issue] = []
    for f in findings:
        if patient_dx(f, Polarity.NEGATED) and f.code and f.code.code in affirmed:
            others = affirmed[f.code.code]
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    stage=Stage.EXTRACT,
                    code="polarity_conflict_in_document",
                    message=(
                        f"'{f.citations[0].quote}' is negated here but affirmed in {len(others)} other "
                        f"finding(s) of this document, e.g. {', '.join(others[:3])}."
                    ),
                    finding_id=f.finding_id,
                    page=f.citations[0].page,
                )
            )
    return issues


def _page_from_ocr(page: PageText, ocr_result: PageOcrResult) -> PageText:
    """Build a PageText with normalized word boxes from an OCR result for an image-only page."""
    if not ocr_result.lines or ocr_result.width_px <= 0 or ocr_result.height_px <= 0:
        return page
    chunks: list[str] = []
    words: list[Word] = []
    cursor = 0
    for ln in ocr_result.lines:
        txt = ln.text.strip()
        if not txt:
            continue
        if chunks:
            chunks.append("\r\n")
            cursor += 2
        start = cursor
        end = start + len(txt)
        chunks.append(txt)
        words.append(
            Word(
                text=txt,
                char_start=start,
                char_end=end,
                bbox=ln.bbox.to_normalized(ocr_result.width_px, ocr_result.height_px),
            )
        )
        cursor = end
    full_text = "".join(chunks)
    if not full_text.strip():
        return page
    return PageText(
        page_number=page.page_number,
        width_pt=page.width_pt,
        height_pt=page.height_pt,
        rotation=page.rotation,
        text=full_text,
        words=words,
        has_text_layer=True,
    )


def _apply_ocr_fallback(
    path: Path,
    pages: list[PageText],
    ocr_fn: PageOcrCallable,
    issues: list[Issue],
) -> tuple[list[PageText], set[int]]:
    """Run OCR on pages lacking a text layer and replace them with OCR-backed PageText."""
    import pypdfium2 as pdfium

    missing_indices = [i for i, p in enumerate(pages) if not p.has_text_layer]
    if not missing_indices:
        return pages, set()
    updated = list(pages)
    recovered: set[int] = set()
    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(str(path))
        try:
            for idx in missing_indices:
                pdf_page = doc[idx]
                try:
                    ocr_res = ocr_fn(pdf_page, idx + 1, DEFAULT_OCR_DPI)
                    rebuilt = _page_from_ocr(updated[idx], ocr_res)
                except Exception as exc:  # noqa: BLE001 - preserve results on all other pages
                    issues.append(
                        Issue(
                            severity=Severity.WARNING,
                            stage=Stage.OCR,
                            code="ocr_page_failed",
                            message=f"OCR could not read this page ({type(exc).__name__}).",
                            page=idx + 1,
                        )
                    )
                    continue
                finally:
                    pdf_page.close()
                if rebuilt.has_text_layer:
                    updated[idx] = rebuilt
                    recovered.add(idx + 1)
                    issues.append(
                        Issue(
                            severity=Severity.INFO,
                            stage=Stage.OCR,
                            code="ocr_text_recovered",
                            message=f"Recovered {len(ocr_res.lines)} OCR lines for review.",
                            page=idx + 1,
                        )
                    )
                else:
                    issues.append(
                        Issue(
                            severity=Severity.WARNING,
                            stage=Stage.OCR,
                            code="ocr_no_text",
                            message=(
                                "OCR produced no text. Check that the optional engine is available "
                                "and the scan is legible."
                            ),
                            page=idx + 1,
                        )
                    )
        finally:
            doc.close()
    issues[:] = [issue for issue in issues if issue.code != "no_text_layer" or issue.page not in recovered]
    return updated, recovered


def extract_document(
    path: Path,
    *,
    extracted_at: str | None = None,
    llm: PageExtractor | None = None,
    llm_config: LLMConfig | None = None,
    propagate_service_dates: bool = False,
    ocr_fn: PageOcrCallable | None = None,
    progress: Progress | None = None,
    verbose: bool = False,
) -> FindingsDocument:
    """Extract cited findings from a PDF.

    `progress` receives one-line status messages (see progress.py): per LLM page, what the model found and
    what became of it; with `verbose`, also one line per LLM finding and per rejected extraction."""
    say = progress or no_progress
    cfg = llm_config or LLMConfig()
    t_start = time.perf_counter()
    say(f"reading {Path(path).name}")
    loaded = load_pdf(Path(path))
    doc_id = loaded.source.document_id
    issues = list(loaded.issues)
    pages, ocr_pages = (
        _apply_ocr_fallback(Path(path), loaded.pages, ocr_fn, issues)
        if ocr_fn is not None
        else (loaded.pages, set())
    )
    n_pages = len(pages)
    no_text = sum(1 for p in pages if not p.has_text_layer)
    say(
        f"{n_pages} pages"
        + (f" ({no_text} without a text layer: nothing extracted from them)" if no_text else "")
    )
    if llm is not None:
        say(f"rules + LLM channel ({cfg.model}); the LLM can take a minute or more per page")
    llm_seconds: list[float] = []

    patient, patient_issues = rules.extract_patient(document_id=doc_id, pages=loaded.pages)
    issues.extend(patient_issues)

    service_dates = process_service_dates(loaded.pages) if propagate_service_dates else {}

    findings: list[Finding] = []
    for page in pages:
        page_ctx: rules.PageContext | None = None
        sd = service_dates.get(page.page_number)
        if sd is not None and sd.source == "propagated" and sd.service_date is not None:
            page_ctx = rules.PageContext(page_date=sd.service_date)
            issues.append(
                _info(
                    "service_date_propagated",
                    f"Propagated service date {sd.service_date} from page {sd.anchored_from_page}.",
                    page.page_number,
                )
            )
        rule_findings, page_issues = rules.extract_page(document_id=doc_id, page=page, ctx=page_ctx)
        issues.extend(page_issues)
        where = f"page {page.page_number}/{n_pages}"

        if page.page_number in ocr_pages:
            findings.extend(
                f.model_copy(
                    update={
                        "status": FindingStatus.NEEDS_REVIEW,
                        "status_reason": "ocr_source_requires_review"
                        if f.status == FindingStatus.ACCEPTED
                        else f.status_reason,
                        "attributes": {**f.attributes, "source_text": "ocr"},
                    }
                )
                for f in rule_findings
            )
            continue

        if llm is None or not page.has_text_layer:
            if llm is not None:
                say(f"{where}: no text layer, skipped")
            findings.extend(rule_findings)
            continue
        if cfg.skip_pages_covered is not None:
            cov = rules_coverage(page, rule_findings)
            if cov >= cfg.skip_pages_covered:
                say(
                    f"{where}: rules {len(rule_findings)} findings; "
                    f"LLM skipped (rules cover {cov:.0%} of lines)"
                )
                issues.append(
                    _info(
                        "llm_skipped_page_covered_by_rules",
                        f"LLM not run: rules cover {cov:.0%} of lines "
                        f"(threshold {cfg.skip_pages_covered:.0%}).",
                        page.page_number,
                    )
                )
                findings.extend(rule_findings)
                continue

        say(f"{where}: rules {len(rule_findings)} findings; running LLM on {len(page.text)} characters ...")
        t0 = time.perf_counter()
        calls_before = len(_call_log(llm))
        try:
            raws = llm(page.text)
        except Exception as exc:  # noqa: BLE001 - the rules result must survive any model failure
            say(
                f"{where}: LLM failed after {format_duration(time.perf_counter() - t0)} "
                f"({type(exc).__name__}); keeping the rules findings only"
            )
            issues.append(
                _info(
                    "llm_failed",
                    f"LLM channel failed on this page ({type(exc).__name__}: {str(exc)[:200]}); rules only.",
                    page.page_number,
                    Severity.WARNING,
                )
            )
            findings.extend(rule_findings)
            continue
        llm_findings, llm_issues = ground_raw_extractions(document_id=doc_id, page=page, raws=raws)
        issues.extend(llm_issues)
        # LangExtract drops a chunk whose reply is not valid JSON (e.g. cut off at the output cap) without
        # raising; the runner records it per call, so report it instead of losing that part of the page.
        page_calls = _call_log(llm)[calls_before:]
        unparsed = sum(1 for c in page_calls if not getattr(c, "parsed", True))
        if unparsed:
            issues.append(
                _info(
                    "llm_output_not_parsed",
                    f"{unparsed} of {len(page_calls)} LLM calls on this page returned output that could not "
                    "be parsed (e.g. cut off at the output cap); that part of the page has no LLM findings.",
                    page.page_number,
                    Severity.WARNING,
                )
            )
        rejected = sum(
            1 for i in llm_issues if i.code in ("llm_ungrounded_rejected", "llm_value_not_in_source")
        )
        took = time.perf_counter() - t0
        issues.append(
            _info(
                "llm_page_stats",
                f"{len(raws)} LLM extractions: {len(llm_findings)} kept, {rejected} rejected, {took:.1f} s.",
                page.page_number,
            )
        )
        llm_seconds.append(took)
        left = sum(1 for p in pages[page.page_number :] if p.has_text_layer)
        eta = f"; about {format_duration(left * sum(llm_seconds) / len(llm_seconds))} left" if left else ""
        merged = reconcile_page(rule_findings, llm_findings, llm_only_policy=cfg.llm_only_policy)
        say(
            f"{where}: LLM done in {format_duration(took)}: {len(raws)} extractions, "
            f"{len(llm_findings)} kept, {rejected} rejected{eta}"
        )
        if progress is not None:
            for line in page_summary(raws, llm_findings, llm_issues, merged):
                say(line)
            if verbose:
                for line in finding_lines(llm_findings, llm_issues, merged):
                    say(line)
        findings.extend(merged)

    if llm is not None and cfg.unload_after and hasattr(llm, "unload"):
        say(f"unloading {cfg.model} from Ollama")
        try:
            llm.unload()
        except Exception as exc:  # noqa: BLE001
            issues.append(_info("llm_unload_failed", f"Could not unload model: {exc}"))

    issues.extend(polarity_conflicts(findings))
    say(
        f"extraction done in {format_duration(time.perf_counter() - t_start)}: "
        f"{len(findings)} findings, {len(issues)} issues"
    )

    channels = [Channel.RULES] + ([Channel.LLM] if llm is not None else [])
    return FindingsDocument(
        extractor=Extractor(
            name="doc2fhir-extract",
            version=__version__,
            channels=channels,
            llm_model=cfg.model if llm is not None else None,
        ),
        extracted_at=extracted_at or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        source=loaded.source,
        patient=patient,
        findings=findings,
        issues=issues,
    )
