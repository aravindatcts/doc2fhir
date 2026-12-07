"""Application-layer pipeline runner: PDF -> grounded findings.json -> FHIR R4 Bundle.

Pure orchestration with no stdout side effects (`print()` lives in `doc2fhir_cli.cli`).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from doc2fhir_contracts import ConversionReport, FindingsDocument
from doc2fhir_extract.llm import CallStat, LangExtractRunner, LLMConfig
from doc2fhir_extract.ocr import default_ocr_page
from doc2fhir_extract.pipeline import extract_document
from doc2fhir_extract.progress import Progress
from doc2fhir_fhir.client import DEFAULT_SERVER, FhirClient
from doc2fhir_fhir.loader import convert_and_load


@dataclass(frozen=True)
class RunResult:
    findings_path: Path
    bundle_path: Path | None = None
    report_path: Path | None = None
    held_back: int = 0
    findings_doc: FindingsDocument | None = None
    conversion_report: ConversionReport | None = None
    llm_calls: tuple[CallStat, ...] = ()


def run_pdf(
    pdf: Path,
    *,
    out_dir: Path | None = None,
    extract_only: bool = False,
    load: bool = False,
    server: str = DEFAULT_SERVER,
    validate: bool = True,
    assume_timezone: str | None = None,
    use_llm: bool = False,
    use_ocr: bool = False,
    llm_config: LLMConfig | None = None,
    propagate_service_dates: bool = False,
    progress: Progress | None = None,
    emit_refuted_conditions: bool = False,
    verbose: bool = False,
) -> RunResult:
    """Run extraction and (unless extract_only) FHIR conversion/loading on an input PDF."""
    if extract_only and load:
        raise ValueError("Cannot combine --extract-only and --load")

    pdf = Path(pdf)
    target_dir = Path(out_dir) if out_dir is not None else pdf.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    stem = pdf.stem

    cfg = llm_config or LLMConfig()
    runner = LangExtractRunner(cfg, progress=progress) if use_llm else None
    doc = extract_document(
        pdf,
        llm=runner,
        llm_config=cfg,
        ocr_fn=default_ocr_page if use_ocr else None,
        propagate_service_dates=propagate_service_dates,
        progress=progress,
        verbose=verbose,
    )

    findings_path = target_dir / f"{stem}.findings.json"
    findings_path.write_text(doc.model_dump_json(indent=2, exclude_none=True) + "\n", encoding="utf-8")
    calls = tuple(runner.calls) if runner is not None else ()

    if extract_only:
        return RunResult(findings_path=findings_path, findings_doc=doc, llm_calls=calls)

    bundle_path = target_dir / f"{stem}.bundle.json"
    report_path = target_dir / f"{stem}.conversion-report.json"

    if load:
        with FhirClient(server) as client:
            report, bundle = convert_and_load(
                doc,
                client=client,
                validate=validate,
                assume_timezone=assume_timezone,
                progress=progress,
                emit_refuted_conditions=emit_refuted_conditions,
            )
    else:
        report, bundle = convert_and_load(
            doc,
            client=None,
            assume_timezone=assume_timezone,
            progress=progress,
            emit_refuted_conditions=emit_refuted_conditions,
        )

    bundle_path.write_text(json.dumps(bundle, indent=2) + "\n", encoding="utf-8")
    report_path.write_text(report.model_dump_json(indent=2, exclude_none=True) + "\n", encoding="utf-8")

    return RunResult(
        findings_path=findings_path,
        bundle_path=bundle_path,
        report_path=report_path,
        held_back=report.summary.resources_held_back,
        findings_doc=doc,
        conversion_report=report,
        llm_calls=calls,
    )
