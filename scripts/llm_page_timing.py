"""Time the LLM channel on chosen pages of a synthetic PDF, at one or more chunk sizes.

Dev/test script, not part of the main program. It calls the local Ollama model (MedGemma) and unloads it
when done. Use synthetic PDFs only. Example (page 8 of this chart is a dense ICU flowsheet):

    uv run python scripts/make_chart.py --days 18 --seed 42 -o samples/chart_18day_sepsis.pdf
    uv run python scripts/llm_page_timing.py samples/chart_18day_sepsis.pdf --pages 8 --chunk-chars 1500 700

For each chunk size and page it prints the per-call progress, then a table: time, model calls, calls whose
reply was lost (cut off at the output cap / not valid JSON), LLM extractions and findings, how many the rules
channel confirms, and answer-key items found when `<pdf stem>.answer-key.json` is next to the PDF.
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol

from doc2fhir_contracts import FindingStatus, ReconciliationStatus
from doc2fhir_extract import rules
from doc2fhir_extract.llm import CallStat, LangExtractRunner, LLMConfig, RawExtraction, ground_raw_extractions
from doc2fhir_extract.llm_report import finding_lines, page_summary
from doc2fhir_extract.pdf import PageText, load_pdf
from doc2fhir_extract.progress import Progress, format_duration
from doc2fhir_extract.reconcile import reconcile_page


class Runner(Protocol):
    calls: list[CallStat]

    def __call__(self, page_text: str) -> list[RawExtraction]: ...


RunnerFactory = Callable[[LLMConfig, Progress], Runner]


@dataclass
class Row:
    chunk_chars: int
    page: int
    seconds: float
    calls: int
    calls_lost: int
    raws: int
    findings: int
    accepted: int
    needs_review: int
    rejected: int
    confirmed_by_rules: int
    key_items: int | None = None
    key_found: int | None = None
    failed: str | None = None


def _key_items(pdf: Path) -> list[dict[str, Any]] | None:
    path = pdf.with_name(pdf.stem + ".answer-key.json")
    return json.loads(path.read_text())["items"] if path.exists() else None


def _time_page(
    runner: Runner,
    page: PageText,
    document_id: str,
    chunk_chars: int,
    key: list[dict[str, Any]] | None,
    say: Progress = print,
    verbose: bool = False,
) -> Row:
    calls_before = len(runner.calls)
    t0 = time.perf_counter()
    try:
        raws = runner(page.text)
    except Exception as exc:  # noqa: BLE001 - report and go on with the next page
        took = time.perf_counter() - t0
        return Row(
            chunk_chars,
            page.page_number,
            took,
            len(runner.calls) - calls_before,
            0,
            0,
            0,
            0,
            0,
            0,
            0,
            failed=f"{type(exc).__name__}: {str(exc)[:120]}",
        )
    took = time.perf_counter() - t0
    calls = runner.calls[calls_before:]
    llm_f, llm_i = ground_raw_extractions(document_id=document_id, page=page, raws=raws)
    rule_f, _ = rules.extract_page(document_id=document_id, page=page)
    merged = reconcile_page(rule_f, llm_f)
    for line in page_summary(raws, llm_f, llm_i, merged) + (
        finding_lines(llm_f, llm_i, merged) if verbose else []
    ):
        say(line)
    row = Row(
        chunk_chars=chunk_chars,
        page=page.page_number,
        seconds=took,
        calls=len(calls),
        calls_lost=sum(1 for c in calls if not c.parsed),
        raws=len(raws),
        findings=len(llm_f),
        accepted=sum(1 for f in llm_f if f.status is FindingStatus.ACCEPTED),
        needs_review=sum(1 for f in llm_f if f.status is FindingStatus.NEEDS_REVIEW),
        rejected=sum(1 for i in llm_i if i.code in ("llm_ungrounded_rejected", "llm_value_not_in_source")),
        confirmed_by_rules=sum(
            1 for f in merged if f.reconciliation_status is ReconciliationStatus.CONFIRMED_BOTH
        ),
    )
    if key is not None:
        items = [it for it in key if it["page"] == page.page_number]
        quotes = [c.quote for f in llm_f for c in f.citations]
        row.key_items = len(items)
        row.key_found = sum(1 for it in items if any(q in it["quote"] or it["quote"] in q for q in quotes))
    return row


def run(
    pdf: Path,
    pages: Sequence[int],
    chunk_sizes: Sequence[int],
    base: LLMConfig,
    *,
    make_runner: RunnerFactory = lambda cfg, say: LangExtractRunner(cfg, progress=say),
    say: Progress = print,
    verbose: bool = False,
) -> list[Row]:
    loaded = load_pdf(pdf)
    by_number = {p.page_number: p for p in loaded.pages}
    missing = [n for n in pages if n not in by_number]
    if missing:
        raise SystemExit(f"{pdf.name} has {len(loaded.pages)} pages; no page {missing}")
    key = _key_items(pdf)
    rows: list[Row] = []
    last: Runner | None = None
    try:
        for size in chunk_sizes:
            cfg = LLMConfig(**{**asdict(base), "chunk_chars": size})
            last = make_runner(cfg, say)
            for n in pages:
                page = by_number[n]
                say(f"chunk_chars={size}, page {n}: {len(page.text)} characters ...")
                row = _time_page(last, page, loaded.source.document_id, size, key, say, verbose)
                say(f"chunk_chars={size}, page {n}: done in {format_duration(row.seconds)}")
                rows.append(row)
    finally:
        unload = getattr(last, "unload", None)
        if callable(unload) and base.unload_after:
            say(f"unloading {base.model}")
            unload()
    return rows


def table(rows: Sequence[Row]) -> str:
    head = [
        "chunk",
        "page",
        "time",
        "calls",
        "lost",
        "extractions",
        "findings",
        "accepted",
        "review",
        "rejected",
        "rules agree",
        "answer key",
    ]
    lines = [head]
    for r in rows:
        key = f"{r.key_found}/{r.key_items}" if r.key_items else "-"
        lines.append(
            [
                str(r.chunk_chars),
                str(r.page),
                format_duration(r.seconds),
                str(r.calls),
                str(r.calls_lost),
                str(r.raws),
                str(r.findings),
                str(r.accepted),
                str(r.needs_review),
                str(r.rejected),
                str(r.confirmed_by_rules),
                key if not r.failed else f"FAILED {r.failed}",
            ]
        )
    widths = [max(len(line[i]) for line in lines) for i in range(len(head))]
    return "\n".join("  ".join(c.ljust(w) for c, w in zip(line, widths, strict=False)) for line in lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf", type=Path, help="synthetic PDF")
    ap.add_argument("--pages", type=int, nargs="+", required=True, help="1-based page numbers")
    ap.add_argument("--chunk-chars", type=int, nargs="+", default=[LLMConfig.chunk_chars], metavar="N")
    ap.add_argument("--max-output-tokens", type=int, default=LLMConfig.max_output_tokens, metavar="N")
    ap.add_argument("--model", default=LLMConfig.model)
    ap.add_argument("--ollama-url", default=LLMConfig.ollama_url)
    ap.add_argument("--keep-loaded", action="store_true", help="don't unload the model when done")
    ap.add_argument("--json", type=Path, help="also write the rows here")
    ap.add_argument("-v", "--verbose", action="store_true", help="print every LLM finding and rejection")
    args = ap.parse_args(argv)

    base = LLMConfig(
        model=args.model,
        ollama_url=args.ollama_url,
        max_output_tokens=args.max_output_tokens,
        unload_after=not args.keep_loaded,
    )
    t0 = time.perf_counter()

    def say(message: str) -> None:
        print(f"[{format_duration(time.perf_counter() - t0):>12}] {message}", flush=True)

    rows = run(args.pdf, args.pages, args.chunk_chars, base, say=say, verbose=args.verbose)
    print("\n" + table(rows))
    if args.json:
        args.json.write_text(json.dumps([asdict(r) for r in rows], indent=2) + "\n")
        print(f"wrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
