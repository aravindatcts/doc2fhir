"""doc2fhir <file.pdf> [--out-dir DIR] [--extract-only | --load] [--llm ...]

Main command-line entry point for doc2fhir. Takes any clinical PDF, runs grounded
extraction (`doc2fhir-extract`), and by default converts accepted findings into a
cited FHIR R4 Bundle (`doc2fhir-fhir`).
"""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

from doc2fhir_extract.llm import LLMConfig
from doc2fhir_extract.progress import stderr_progress
from doc2fhir_fhir.client import DEFAULT_SERVER

from doc2fhir_cli.runner import RunResult as RunResult
from doc2fhir_cli.runner import run_pdf as run_pdf


def _print_result(pdf: Path, result: RunResult) -> None:
    doc = result.findings_doc
    if doc is not None:
        status = Counter(f.status.value for f in doc.findings)
        print(f"{pdf.name}: {doc.source.page_count} pages, {len(doc.findings)} findings {dict(status)}")
        if result.llm_calls:
            recon = Counter(f.reconciliation_status.value for f in doc.findings)
            ok = sum(c.parsed for c in result.llm_calls)
            secs = sum(c.seconds for c in result.llm_calls)
            print(
                f"channels: {dict(recon)} | LLM: {len(result.llm_calls)} calls, "
                f"{ok} well-formed, {secs:.0f} s"
            )
    print(f"wrote {result.findings_path}")

    report = result.conversion_report
    if report is not None and result.bundle_path is not None and result.report_path is not None:
        s = report.summary
        print(
            f"fhir: {s.findings_converted}/{s.findings_total} findings converted, "
            f"{s.resources_total} resources ({s.resources_held_back} held back, {s.resources_loaded} loaded)"
        )
        print(f"wrote {result.bundle_path} and {result.report_path}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="doc2fhir",
        description="Extract grounded clinical findings from a PDF and convert them to FHIR R4.",
    )
    ap.add_argument("pdf", type=Path, help="Input clinical PDF")
    ap.add_argument(
        "-o",
        "--out-dir",
        type=Path,
        default=None,
        help="Output directory for findings/bundle/report (default: same directory as PDF)",
    )
    ap.add_argument(
        "--propagate-service-dates",
        action="store_true",
        help="Propagate explicit service dates forward across unanchored intermediate pages",
    )
    ap.add_argument("-q", "--quiet", action="store_true", help="Don't print progress to stderr")
    ap.add_argument("--ocr", action="store_true", help="Use the optional RapidOCR engine on image-only pages")
    ap.add_argument(
        "-v", "--verbose", action="store_true", help="With --llm, print every LLM finding and rejection"
    )
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument(
        "--extract-only",
        action="store_true",
        help="Stop after writing <stem>.findings.json (skip FHIR conversion)",
    )
    mode.add_argument(
        "--load",
        action="store_true",
        help="Validate and load converted FHIR resources to --server",
    )

    llm_grp = ap.add_argument_group("LLM channel (MedGemma via LangExtract)")
    llm_grp.add_argument("--llm", action="store_true", help="Enable the MedGemma/LangExtract channel")
    llm_grp.add_argument("--model", default=LLMConfig.model, help="Ollama model name")
    llm_grp.add_argument("--ollama-url", default=LLMConfig.ollama_url, help="Ollama base URL")
    llm_grp.add_argument(
        "--llm-only-policy",
        choices=["review", "accept_if_exact"],
        default=LLMConfig.llm_only_policy,
    )
    llm_grp.add_argument("--llm-skip-covered", type=float, default=None, metavar="SHARE")
    llm_grp.add_argument("--keep-loaded", action="store_true", help="Keep model loaded in Ollama after run")
    llm_grp.add_argument(
        "--llm-chunk-chars",
        type=int,
        default=LLMConfig.chunk_chars,
        metavar="N",
        help="characters of page text per model call; smaller helps dense tables fit the output cap",
    )
    llm_grp.add_argument(
        "--llm-max-output-tokens",
        type=int,
        default=LLMConfig.max_output_tokens,
        metavar="N",
        help="output cap per model call; a reply cut off at the cap is lost and reported",
    )

    fhir_grp = ap.add_argument_group("FHIR conversion / loading")
    fhir_grp.add_argument("--server", default=DEFAULT_SERVER, help="FHIR server base URL (with --load)")
    fhir_grp.add_argument("--assume-timezone", default=None, help="IANA zone for stated times without a zone")
    fhir_grp.add_argument("--no-validate", action="store_true", help="Skip $validate during --load")
    fhir_grp.add_argument(
        "--emit-refuted-conditions",
        action="store_true",
        help="Also convert negated diagnoses ('No evidence of X') to Conditions with "
        "verificationStatus=refuted (default: skipped as negated_mention, listed in the conversion report)",
    )

    args = ap.parse_args(argv)
    cfg = LLMConfig(
        model=args.model,
        ollama_url=args.ollama_url,
        llm_only_policy=args.llm_only_policy,
        skip_pages_covered=args.llm_skip_covered,
        unload_after=not args.keep_loaded,
        chunk_chars=args.llm_chunk_chars,
        max_output_tokens=args.llm_max_output_tokens,
    )
    result = run_pdf(
        args.pdf,
        out_dir=args.out_dir,
        extract_only=args.extract_only,
        load=args.load,
        server=args.server,
        validate=not args.no_validate,
        assume_timezone=args.assume_timezone,
        use_llm=args.llm,
        use_ocr=args.ocr,
        llm_config=cfg,
        propagate_service_dates=args.propagate_service_dates,
        progress=None if args.quiet else stderr_progress(),
        emit_refuted_conditions=args.emit_refuted_conditions,
        verbose=args.verbose,
    )
    _print_result(args.pdf, result)
    return 1 if result.held_back else 0


if __name__ == "__main__":
    raise SystemExit(main())
