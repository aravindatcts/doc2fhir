"""doc2fhir-api: run the local FastAPI server for the doc2fhir React viewer."""

from __future__ import annotations

import argparse
from pathlib import Path

import uvicorn
from doc2fhir_fhir.cli import DEFAULT_SERVER

from doc2fhir_api.app import DEFAULT_SESSIONS_DIR, DEFAULT_SUMMARY_MODEL, create_app


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="doc2fhir-api", description="Run the local doc2fhir viewer API server.")
    ap.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    ap.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000)")
    ap.add_argument(
        "--sessions-dir",
        type=Path,
        default=DEFAULT_SESSIONS_DIR,
        help="Directory for local run sessions (default: out/viewer_sessions)",
    )
    ap.add_argument(
        "--fhir-server",
        default=DEFAULT_SERVER,
        help=f"FHIR server read (GET only) for patient timelines (default: {DEFAULT_SERVER})",
    )
    ap.add_argument(
        "--no-fhir-server",
        action="store_true",
        help="Build timelines from the run's bundle only; do not read the FHIR server",
    )
    ap.add_argument(
        "--fhir-cache-ttl",
        type=float,
        default=60.0,
        help="Seconds to reuse a FHIR server read per patient (default: 60; 0 disables the cache)",
    )
    ap.add_argument(
        "--summary-model",
        default=DEFAULT_SUMMARY_MODEL,
        help=f"Ollama model for the clinical-course summary (default: {DEFAULT_SUMMARY_MODEL})",
    )
    ap.add_argument("--ollama-url", default="http://localhost:11434", help="Ollama base URL")
    args = ap.parse_args(argv)
    application = create_app(
        sessions_dir=args.sessions_dir,
        fhir_base_url=None if args.no_fhir_server else args.fhir_server,
        fhir_cache_ttl_s=args.fhir_cache_ttl,
        summary_model=args.summary_model,
        ollama_url=args.ollama_url,
    )
    uvicorn.run(application, host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
