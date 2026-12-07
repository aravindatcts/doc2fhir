"""FastAPI backend for uploading synthetic PDFs, persisting run status in SQLite, and starting LLM runs."""

from __future__ import annotations

import json
import threading
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from doc2fhir_cli.cli import RunResult, run_pdf
from doc2fhir_extract.progress import Progress, stderr_progress
from doc2fhir_fhir.cli import DEFAULT_SERVER
from fastapi import FastAPI, File, HTTPException, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from doc2fhir_api.fhir_source import fetch_patient_resources
from doc2fhir_api.store import RunRecord, RunStore
from doc2fhir_api.timeline import (
    ServerSnapshot,
    TimelineResponse,
    build_timeline,
    bundle_resources,
    find_patient,
)

DEFAULT_MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB
DEFAULT_SESSIONS_DIR = Path("out") / "viewer_sessions"
UPLOADED_MESSAGE = "Uploaded. Ready to start extraction."
PROCESSING_MESSAGE = "Processing with LLM — file will be available in a few minutes."

PdfRunner = Callable[[Path, Path], RunResult]


def _default_runner(pdf_path: Path, out_dir: Path, progress: Progress | None = None) -> RunResult:
    """Always run doc2fhir with LLM enabled and offline FHIR conversion (never writes to HAPI)."""
    return run_pdf(pdf_path, out_dir=out_dir, use_llm=True, load=False, progress=progress)


def _summary_payload(rec: RunRecord) -> dict[str, Any]:
    return {
        "run_id": rec.run_id,
        "filename": rec.filename,
        "status": rec.status,
        "message": rec.message,
        "error": rec.error,
        "page_count": rec.page_count,
        "findings_count": rec.findings_count,
        "created_at": rec.created_at,
        "updated_at": rec.updated_at,
        "pdf_url": f"/api/runs/{rec.run_id}/pdf",
    }


def create_app(
    *,
    sessions_dir: Path = DEFAULT_SESSIONS_DIR,
    runner: PdfRunner | None = None,
    max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
    fhir_base_url: str | None = None,
    fhir_transport: httpx.BaseTransport | None = None,
) -> FastAPI:
    """`fhir_base_url`: FHIR server read (GET only) for the patient timeline; None leaves it out."""
    app = FastAPI(title="doc2fhir Viewer API", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )

    base_dir = Path(sessions_dir)
    base_dir.mkdir(parents=True, exist_ok=True)
    store = RunStore(base_dir / "runs.db")
    store.recover_orphaned_runs()

    def _run_background(rec: RunRecord, session_dir: Path) -> None:
        emit = stderr_progress()

        def on_progress(msg: str) -> None:
            emit(f"[{rec.run_id}] {msg}")
            store.update_message(rec.run_id, f"{PROCESSING_MESSAGE} ({msg})")

        try:
            if runner is not None:
                res = runner(rec.pdf_path, session_dir)
            else:
                res = _default_runner(rec.pdf_path, session_dir, progress=on_progress)
        except Exception as exc:  # noqa: BLE001 - surface pipeline errors cleanly to dashboard
            store.mark_failed(rec.run_id, error=f"{type(exc).__name__}: {exc}")
            return

        page_count: int | None = None
        findings_count: int | None = None
        if res.findings_path.exists():
            parsed = json.loads(res.findings_path.read_text())
            page_count = parsed.get("source", {}).get("page_count")
            findings_count = len(parsed.get("findings", []))

        store.mark_completed(
            rec.run_id,
            findings_path=res.findings_path,
            bundle_path=res.bundle_path,
            report_path=res.report_path,
            page_count=page_count,
            findings_count=findings_count,
        )

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/runs")
    def list_runs() -> dict[str, Any]:
        return {"runs": [_summary_payload(rec) for rec in store.list_all()]}

    @app.post("/api/runs", status_code=status.HTTP_201_CREATED)
    async def create_run(file: UploadFile = File(...)) -> dict[str, Any]:  # noqa: B008
        filename = Path(file.filename or "upload.pdf").name
        content = await file.read()
        if len(content) > max_upload_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"Uploaded file exceeds limit of {max_upload_bytes} bytes.",
            )
        if not filename.lower().endswith(".pdf") or not content.startswith(b"%PDF-"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only valid PDF files are accepted.",
            )

        run_id = uuid.uuid4().hex[:12]
        session_dir = base_dir / run_id
        session_dir.mkdir(parents=True, exist_ok=True)
        pdf_path = session_dir / filename
        pdf_path.write_bytes(content)

        rec = store.create(
            run_id=run_id,
            filename=filename,
            pdf_path=pdf_path,
            message=UPLOADED_MESSAGE,
        )
        return _summary_payload(rec)

    @app.post("/api/runs/{run_id}/start", status_code=status.HTTP_202_ACCEPTED)
    def start_run(run_id: str) -> dict[str, Any]:
        existing = store.get(run_id)
        if existing is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found.")
        if existing.status == "processing":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Extraction already running.")
        if not existing.pdf_path.exists():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stored PDF file missing.")

        started = store.mark_processing(run_id, message=PROCESSING_MESSAGE)
        if started is None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Extraction already running.")

        session_dir = started.pdf_path.parent
        thread = threading.Thread(target=_run_background, args=(started, session_dir), daemon=True)
        thread.start()
        return _summary_payload(started)

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str) -> dict[str, Any]:
        rec = store.get(run_id)
        if rec is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found.")

        payload = _summary_payload(rec)
        if rec.status == "completed" and rec.findings_path and rec.findings_path.exists():
            payload["findings"] = json.loads(rec.findings_path.read_text())
            if rec.bundle_path and rec.bundle_path.exists():
                payload["bundle"] = json.loads(rec.bundle_path.read_text())
            if rec.report_path and rec.report_path.exists():
                payload["conversion_report"] = json.loads(rec.report_path.read_text())
        return payload

    @app.get("/api/runs/{run_id}/pdf")
    def get_run_pdf(run_id: str) -> FileResponse:
        rec = store.get(run_id)
        if rec is None or not rec.pdf_path.exists():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PDF not found.")
        return FileResponse(path=rec.pdf_path, media_type="application/pdf", filename=rec.filename)

    @app.get("/api/runs/{run_id}/timeline", response_model=TimelineResponse)
    def get_timeline(run_id: str) -> TimelineResponse:
        """Patient timeline for one run: its FHIR bundle combined with the FHIR server's resources."""
        rec = store.get(run_id)
        if rec is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found.")
        if rec.status != "completed":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Run is {rec.status}; the timeline is available once it has completed.",
            )
        if rec.bundle_path is None or not rec.bundle_path.exists():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="FHIR bundle not found for run."
            )
        bundle = json.loads(rec.bundle_path.read_text())
        patient = find_patient(bundle_resources(bundle))
        if fhir_base_url is None:
            server = ServerSnapshot(status="disabled")
        elif patient is None:
            server = ServerSnapshot(status="not_queried", base_url=fhir_base_url.rstrip("/"))
        else:
            server = fetch_patient_resources(fhir_base_url, patient, transport=fhir_transport)
        return build_timeline(run_id, bundle, server)

    return app


app = create_app(fhir_base_url=DEFAULT_SERVER)
