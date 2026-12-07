"""doc2fhir <file.pdf> [--out-dir DIR] [--extract-only | --load] [--llm ...]

Main command-line entry point for doc2fhir. Takes any clinical PDF, runs grounded
extraction (`doc2fhir-extract`), and by default converts accepted findings into a
cited FHIR R4 Bundle (`doc2fhir-fhir`).
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from doc2fhir_extract.llm import LangExtractRunner, LLMConfig
from doc2fhir_extract.pipeline import extract_document
from doc2fhir_extract.progress import Progress, stderr_progress
from doc2fhir_fhir.cli import DEFAULT_SERVER
from doc2fhir_fhir.client import FhirClient
from doc2fhir_fhir.loader import convert_and_load


@dataclass(frozen=True)
class RunResult:
    findings_path: Path
    bundle_path: Path | None = None
    report_path: Path | None = None
    held_back: int = 0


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
        propagate_service_dates=propagate_service_dates,
        progress=progress,
        verbose=verbose,
    )

    findings_path = target_dir / f"{stem}.findings.json"
    findings_path.write_text(doc.model_dump_json(indent=2, exclude_none=True) + "\n")

    status = Counter(f.status.value for f in doc.findings)
    print(f"{pdf.name}: {doc.source.page_count} pages, {len(doc.findings)} findings {dict(status)}")
    if runner is not None:
        recon = Counter(f.reconciliation_status.value for f in doc.findings)
        ok = sum(c.parsed for c in runner.calls)
        secs = sum(c.seconds for c in runner.calls)
        print(f"channels: {dict(recon)} | LLM: {len(runner.calls)} calls, {ok} well-formed, {secs:.0f} s")
    print(f"wrote {findings_path}")

    if extract_only:
        return RunResult(findings_path=findings_path)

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

    bundle_path.write_text(json.dumps(bundle, indent=2) + "\n")
    report_path.write_text(report.model_dump_json(indent=2, exclude_none=True) + "\n")

    s = report.summary
    print(
        f"fhir: {s.findings_converted}/{s.findings_total} findings converted, "
        f"{s.resources_total} resources ({s.resources_held_back} held back, {s.resources_loaded} loaded)"
    )
    print(f"wrote {bundle_path} and {report_path}")
    return RunResult(
        findings_path=findings_path,
        bundle_path=bundle_path,
        report_path=report_path,
        held_back=s.resources_held_back,
    )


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
        llm_config=cfg,
        propagate_service_dates=args.propagate_service_dates,
        progress=None if args.quiet else stderr_progress(),
        emit_refuted_conditions=args.emit_refuted_conditions,
        verbose=args.verbose,
    )
    return 1 if result.held_back else 0


if __name__ == "__main__":
    raise SystemExit(main())
