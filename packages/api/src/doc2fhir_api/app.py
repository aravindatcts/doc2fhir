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

from doc2fhir_api.fhir_source import ServerCache
from doc2fhir_api.store import RunRecord, RunStore
from doc2fhir_api.summary import ClinicalSummary, SummaryLLM, ollama_llm, summarize
from doc2fhir_api.timeline import (
    RunInput,
    RunRef,
    ServerSnapshot,
    TimelineResponse,
    build_timeline,
    bundle_resources,
    find_patient,
    merge_runs,
)

DEFAULT_MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB
DEFAULT_SESSIONS_DIR = Path("out") / "viewer_sessions"
UPLOADED_MESSAGE = "Uploaded. Ready to start extraction."
PROCESSING_MESSAGE = "Processing with LLM — file will be available in a few minutes."
DEFAULT_SUMMARY_MODEL = "medgemma2:e4b"  # same local model as the extraction channel

PdfRunner = Callable[[Path, Path], RunResult]


def _default_runner(pdf_path: Path, out_dir: Path, progress: Progress | None = None) -> RunResult:
    """Always run doc2fhir with LLM enabled and offline FHIR conversion (never writes to HAPI)."""
    return run_pdf(pdf_path, out_dir=out_dir, use_llm=True, load=False, progress=progress)


def _read_json(path: Path | None) -> dict[str, Any] | None:
    if path is None or not path.exists():
        return None
    data = json.loads(path.read_text())
    return data if isinstance(data, dict) else None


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
    fhir_cache_ttl_s: float = 60.0,
    summary_llm: SummaryLLM | None = None,
    summary_model: str = DEFAULT_SUMMARY_MODEL,
    ollama_url: str = "http://localhost:11434",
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
    server_cache = ServerCache(ttl_s=fhir_cache_ttl_s)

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
    def get_timeline(run_id: str, refresh: bool = False) -> TimelineResponse:
        """Patient timeline for one run: its FHIR bundle combined with the FHIR server's resources."""
        return _run_timeline(run_id, refresh)

    def _run_timeline(run_id: str, refresh: bool = False) -> TimelineResponse:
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
            server = server_cache.get_or_fetch(
                fhir_base_url, patient, refresh=refresh, transport=fhir_transport
            )
        findings = _read_json(rec.findings_path)
        timeline = build_timeline(run_id, bundle, server, findings)
        timeline.runs = [
            RunRef(
                run_id=rec.run_id,
                filename=rec.filename,
                document_id=((findings or {}).get("source") or {}).get("document_id"),
                created_at=rec.created_at,
            )
        ]
        return timeline

    @app.get("/api/patients/{patient_id}/timeline", response_model=TimelineResponse)
    def get_patient_timeline(patient_id: str, refresh: bool = False) -> TimelineResponse:
        """One timeline from every completed run of this patient (each document once, its latest run),
        combined with the FHIR server's resources."""
        inputs: list[RunInput] = []
        for rec in store.list_all():
            if rec.status != "completed":
                continue
            bundle = _read_json(rec.bundle_path)
            if bundle is None:
                continue
            p = find_patient(bundle_resources(bundle))
            if p is None or p.id != patient_id:
                continue
            inputs.append(
                RunInput(rec.run_id, rec.created_at, bundle, _read_json(rec.findings_path), rec.filename)
            )
        if not inputs:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="No completed run for this patient."
            )
        bundle, findings, refs, merge_issues = merge_runs(inputs)
        patient = find_patient(bundle_resources(bundle))
        if fhir_base_url is None or patient is None:
            server = ServerSnapshot(status="disabled")
        else:
            server = server_cache.get_or_fetch(
                fhir_base_url, patient, refresh=refresh, transport=fhir_transport
            )
        timeline = build_timeline(f"patient:{patient_id}", bundle, server, findings)
        timeline.runs = refs
        timeline.issues = [*merge_issues, *timeline.issues]
        return timeline

    # --- clinical-course summary (model-written, checked against the timeline; decision 0008) ---------------
    summary_running: set[str] = set()
    summary_lock = threading.Lock()

    def _summary_path(run_id: str) -> Path:
        rec = store.get(run_id)
        if rec is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found.")
        return rec.pdf_path.parent / "clinical-summary.json"

    @app.get("/api/runs/{run_id}/summary", response_model=ClinicalSummary)
    def get_summary(run_id: str) -> ClinicalSummary:
        path = _summary_path(run_id)
        if not path.exists():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No summary yet.")
        return ClinicalSummary.model_validate_json(path.read_text())

    @app.post("/api/runs/{run_id}/summary", response_model=ClinicalSummary)
    def create_summary(run_id: str) -> ClinicalSummary:
        """Write the clinical course from this run's timeline with the summary model, check every sentence
        and keep the result. Takes as long as one model call (minutes on a local model)."""
        path = _summary_path(run_id)
        timeline = _run_timeline(run_id)
        with summary_lock:
            if run_id in summary_running:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Summary already running.")
            summary_running.add(run_id)
        try:
            llm = summary_llm or ollama_llm(summary_model, ollama_url)
            result = summarize(timeline, llm, model=summary_model)
        finally:
            with summary_lock:
                summary_running.discard(run_id)
        if result.status not in ("model_error",):
            path.write_text(result.model_dump_json(indent=2))
        return result

    return app


app = create_app(fhir_base_url=DEFAULT_SERVER)
