"""doc2fhir-api: run the local FastAPI server for the doc2fhir React viewer."""

from __future__ import annotations

import argparse
from pathlib import Path

import uvicorn

from doc2fhir_api.bootstrap import create_app
from doc2fhir_api.config import DEFAULT_ENV_FILE, load_config, validate_bind_security


def main(argv: list[str] | None = None) -> int:
    # Pre-parse --env-file so CLI defaults come from the selected .env + environment variables.
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE)
    pre_args, _ = pre.parse_known_args(argv)
    cfg = load_config(pre_args.env_file)

    ap = argparse.ArgumentParser(
        prog="doc2fhir-api",
        parents=[pre],
        description="Run the local doc2fhir viewer API server (configured via .env / DOC2FHIR_* env vars).",
    )
    ap.add_argument("--host", default=cfg.host, help=f"Bind host (default: {cfg.host})")
    ap.add_argument("--port", type=int, default=cfg.port, help=f"Bind port (default: {cfg.port})")
    ap.add_argument(
        "--sessions-dir",
        type=Path,
        default=cfg.sessions_dir,
        help=f"Directory for local run sessions (default: {cfg.sessions_dir})",
    )
    ap.add_argument(
        "--fhir-server",
        default=cfg.fhir_server,
        help=f"FHIR server read (GET only) for patient timelines (default: {cfg.fhir_server})",
    )
    ap.add_argument(
        "--no-fhir-server",
        action="store_true",
        help="Build timelines from the run's bundle only; do not read the FHIR server",
    )
    ap.add_argument(
        "--fhir-cache-ttl",
        type=float,
        default=cfg.fhir_cache_ttl_s,
        help=f"Seconds to reuse a FHIR server read per patient (default: {cfg.fhir_cache_ttl_s:g})",
    )
    ap.add_argument(
        "--summary-model",
        default=cfg.summary_model,
        help=f"Ollama model for the clinical-course summary (default: {cfg.summary_model})",
    )
    ap.add_argument(
        "--ollama-url",
        default=cfg.ollama_url,
        help=f"Ollama base URL (default: {cfg.ollama_url})",
    )
    args = ap.parse_args(argv)

    validate_bind_security(args.host, cfg.api_token)
    application = create_app(
        config=cfg,
        sessions_dir=args.sessions_dir,
        fhir_base_url=None if args.no_fhir_server else args.fhir_server,
        fhir_cache_ttl_s=args.fhir_cache_ttl,
        summary_model=args.summary_model,
        ollama_url=args.ollama_url,
    )
    uvicorn.run(application, host=args.host, port=args.port, access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
