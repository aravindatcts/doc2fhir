"""doc2fhir-extract <file.pdf> [-o findings.json] [--llm ...]"""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

from doc2fhir_extract.llm import LangExtractRunner, LLMConfig
from doc2fhir_extract.ocr import default_ocr_page
from doc2fhir_extract.pipeline import extract_document
from doc2fhir_extract.progress import stderr_progress


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="doc2fhir-extract", description="Extract cited findings from a PDF.")
    ap.add_argument("pdf", type=Path)
    ap.add_argument("-o", "--output", type=Path, help="findings.json path (default: <pdf>.findings.json)")
    ap.add_argument("-q", "--quiet", action="store_true", help="don't print progress to stderr")
    ap.add_argument("--ocr", action="store_true", help="use the optional RapidOCR engine on image-only pages")
    ap.add_argument(
        "-v", "--verbose", action="store_true", help="with --llm, print every LLM finding and rejection"
    )
    g = ap.add_argument_group("LLM channel (MedGemma via LangExtract; needs the 'langextract' extra)")
    g.add_argument("--llm", action="store_true", help="also run the LLM channel and compare with the rules")
    g.add_argument("--model", default=LLMConfig.model)
    g.add_argument("--ollama-url", default=LLMConfig.ollama_url)
    g.add_argument(
        "--llm-only-policy",
        choices=["review", "accept_if_exact"],
        default="review",
        help="what to do with facts only the LLM found (default: send to review)",
    )
    g.add_argument(
        "--llm-skip-covered",
        type=float,
        default=None,
        metavar="SHARE",
        help="skip the LLM on pages where rules cover at least this share of lines (e.g. 0.6)",
    )
    g.add_argument("--keep-loaded", action="store_true", help="don't unload the model when done")
    g.add_argument(
        "--llm-chunk-chars",
        type=int,
        default=LLMConfig.chunk_chars,
        metavar="N",
        help="characters of page text per model call; smaller helps dense tables fit the output cap",
    )
    g.add_argument(
        "--llm-max-output-tokens",
        type=int,
        default=LLMConfig.max_output_tokens,
        metavar="N",
        help="output cap per model call; a reply cut off at the cap is lost and reported",
    )
    args = ap.parse_args(argv)

    progress = None if args.quiet else stderr_progress()
    runner = None
    cfg = LLMConfig(
        model=args.model,
        ollama_url=args.ollama_url,
        llm_only_policy=args.llm_only_policy,
        skip_pages_covered=args.llm_skip_covered,
        unload_after=not args.keep_loaded,
        chunk_chars=args.llm_chunk_chars,
        max_output_tokens=args.llm_max_output_tokens,
    )
    if args.llm:
        runner = LangExtractRunner(cfg, progress=progress)

    doc = extract_document(
        args.pdf,
        llm=runner,
        llm_config=cfg,
        ocr_fn=default_ocr_page if args.ocr else None,
        progress=progress,
        verbose=args.verbose,
    )
    out = args.output or args.pdf.with_suffix(".findings.json")
    out.write_text(doc.model_dump_json(indent=2, exclude_none=True) + "\n")

    status = Counter(f.status.value for f in doc.findings)
    recon = Counter(f.reconciliation_status.value for f in doc.findings)
    severity = Counter(i.severity.value for i in doc.issues)
    print(f"{args.pdf.name}: {doc.source.page_count} pages, {len(doc.findings)} findings {dict(status)}")
    if runner is not None:
        print(f"channels: {dict(recon)}")
        ok = sum(c.parsed for c in runner.calls)
        secs = sum(c.seconds for c in runner.calls)
        print(f"LLM: {len(runner.calls)} calls, {ok} well-formed, {secs:.0f} s total")
    print(f"issues: {dict(severity)}")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
