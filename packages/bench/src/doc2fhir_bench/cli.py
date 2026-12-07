"""doc2fhir-bench: record model runs on a synthetic chart, then score them against its answer key.

    # 1. record (one model at a time; resumable; synthetic PDFs only)
    doc2fhir-bench record samples/chart_5day_sepsis.pdf --model medgemma2:e4b
    doc2fhir-bench record chart.pdf --model qwen2.5:7b --workers 4 --backend "Kaggle T4, Ollama"
    doc2fhir-bench record chart.pdf --model google/medgemma-27b-it --provider openai \\
        --base-url http://localhost:8000/v1 --workers 16 --backend "Kaggle TPU v5e-8, vLLM bf16"

    # 2. score every run recorded for this PDF and write the report (no model needed)
    doc2fhir-bench score samples/chart_5day_sepsis.pdf --out docs/benchmarks/2026-12-medgemma2
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from doc2fhir_contracts import AnswerKeyDocument
from doc2fhir_extract.llm import LLMConfig
from doc2fhir_extract.progress import stderr_progress

from doc2fhir_bench import report
from doc2fhir_bench.runs import determinism, find_runs, load_run, record
from doc2fhir_bench.score import score

DEFAULT_RUNS = Path("bench/runs")


def _record(args: argparse.Namespace) -> int:
    cfg = LLMConfig(
        model=args.model,
        ollama_url=args.ollama_url,
        provider=args.provider,
        base_url=args.base_url,
        chunk_chars=args.chunk_chars,
        max_output_tokens=args.max_output_tokens,
        timeout_s=args.timeout,
        unload_after=not args.keep_loaded,
    )
    out = record(
        args.pdf,
        cfg,
        root=args.runs,
        pages=args.pages,
        workers=args.workers,
        tag=args.tag,
        backend=args.backend,
        retry_failed=args.retry_failed,
        say=stderr_progress(),
    )
    print(out)
    return 0


def _score(args: argparse.Namespace) -> int:
    key_path = args.key or args.pdf.with_name(args.pdf.stem + ".answer-key.json")
    key = AnswerKeyDocument.model_validate_json(key_path.read_text())
    runs = find_runs(args.runs, args.pdf)
    if args.models:
        runs = [r for r in runs if r.name in args.models or r.model in args.models]
    result = score(args.pdf, key, runs, pages=args.pages).to_dict()
    md = report.render(result, target=args.target, title=args.title)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.with_suffix(".json").write_text(json.dumps(result, indent=1, default=str) + "\n")
        args.out.with_suffix(".md").write_text(md + "\n")
        print(f"wrote {args.out.with_suffix('.md')} and {args.out.with_suffix('.json')}")
    else:
        print(md)
    return 0


def _determinism(args: argparse.Namespace) -> int:
    print(json.dumps(determinism(load_run(args.a), load_run(args.b))))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="doc2fhir-bench", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="command", required=True)

    r = sub.add_parser("record", help="record one model's raw output for each page of a synthetic PDF")
    r.add_argument("pdf", type=Path)
    r.add_argument("--model", required=True, help="Ollama tag, or the served model id with --provider openai")
    r.add_argument("--runs", type=Path, default=DEFAULT_RUNS, help=f"runs root (default {DEFAULT_RUNS})")
    r.add_argument("--pages", type=int, nargs="+", help="1-based pages (default: all)")
    r.add_argument("--workers", type=int, default=1, help="pages in parallel (needs a server that batches)")
    r.add_argument("--provider", choices=["ollama", "openai"], default="ollama")
    r.add_argument("--base-url", help="OpenAI-compatible server, e.g. http://localhost:8000/v1 (vLLM)")
    r.add_argument("--ollama-url", default=LLMConfig.ollama_url)
    r.add_argument("--chunk-chars", type=int, default=LLMConfig.chunk_chars)
    r.add_argument("--max-output-tokens", type=int, default=LLMConfig.max_output_tokens)
    r.add_argument("--timeout", type=int, default=LLMConfig.timeout_s, help="seconds per model call")
    r.add_argument("--tag", help="record a separate run of the same model (e.g. 'rerun', 'chunk700')")
    r.add_argument("--backend", default="", help="free text for the report, e.g. 'M4 16 GB, Ollama nvfp4'")
    r.add_argument("--retry-failed", action="store_true", help="re-record pages whose recording failed")
    r.add_argument("--keep-loaded", action="store_true", help="don't unload the model when done")
    r.set_defaults(func=_record)

    s = sub.add_parser("score", help="score all runs recorded for a PDF and write the report")
    s.add_argument("pdf", type=Path)
    s.add_argument(
        "--key", type=Path, help="answer key (default: <pdf stem>.answer-key.json next to the PDF)"
    )
    s.add_argument("--runs", type=Path, default=DEFAULT_RUNS)
    s.add_argument("--models", nargs="+", help="only these runs (model tag or model@tag)")
    s.add_argument("--pages", type=int, nargs="+", help="score only these pages (e.g. after a smoke run)")
    s.add_argument("--target", help="the model the 'edge' section is about (default: medgemma2*)")
    s.add_argument("--title")
    s.add_argument("--out", type=Path, help="write <out>.md and <out>.json (default: print the report)")
    s.set_defaults(func=_score)

    d = sub.add_parser("determinism", help="compare two recordings of the same model page by page")
    d.add_argument("a", type=Path, help="run directory")
    d.add_argument("b", type=Path, help="run directory")
    d.set_defaults(func=_determinism)

    args = ap.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
