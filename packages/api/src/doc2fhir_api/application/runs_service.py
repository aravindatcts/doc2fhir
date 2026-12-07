"""Runs application service: PDF upload, listing, detail retrieval, and bounded background extraction."""

from __future__ import annotations

import logging
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from doc2fhir_api.application.errors import (
    ConflictError,
    NotFoundError,
    PayloadTooLargeError,
    RunUnavailableError,
    ValidationFailedError,
)
from doc2fhir_api.application.ports import (
    ArtifactStore,
    ExtractionOutput,
    ExtractionPort,
    ProgressCallback,
    RunRecord,
    RunRepository,
)
from doc2fhir_api.domain.timeline_builder import bundle_resources, find_patient

logger = logging.getLogger(__name__)

UPLOADED_MESSAGE = "Uploaded. Ready to start extraction."
PROCESSING_MESSAGE = "Processing with LLM — file will be available in a few minutes."
QUEUED_MESSAGE = "Queued for extraction."


@dataclass(frozen=True)
class RunDetail:
    record: RunRecord
    findings: dict[str, Any] | None = None
    bundle: dict[str, Any] | None = None
    conversion_report: dict[str, Any] | None = None


@dataclass(frozen=True)
class RunListPage:
    runs: list[RunRecord]
    total: int
    limit: int | None
    offset: int


class RunsService:
    """Coordinates PDF run lifecycle, artifact storage, and bounded background extraction."""

    def __init__(
        self,
        *,
        repo: RunRepository,
        artifacts: ArtifactStore,
        extractor: ExtractionPort,
        executor: ThreadPoolExecutor,
        max_upload_bytes: int,
        max_workers: int,
        max_queued: int,
        progress_sink: ProgressCallback | None = None,
    ) -> None:
        self._repo = repo
        self._artifacts = artifacts
        self._extractor = extractor
        self._executor = executor
        self._max_upload_bytes = max_upload_bytes
        self._progress_sink = progress_sink
        self._max_workers = max_workers
        self._max_admitted = max_workers + max_queued
        self._admitted = 0
        self._admission_lock = threading.Lock()

    def list_runs(self, *, limit: int | None = None, offset: int = 0) -> RunListPage:
        runs = self._repo.list_all(limit=limit, offset=offset)
        total = self._repo.count_all()
        return RunListPage(runs=runs, total=total, limit=limit, offset=offset)

    def create_run(self, *, raw_filename: str | None, content: bytes) -> RunRecord:
        filename = Path(raw_filename or "upload.pdf").name
        if len(content) > self._max_upload_bytes:
            raise PayloadTooLargeError(f"Uploaded file exceeds limit of {self._max_upload_bytes} bytes.")
        if (
            not filename
            or filename.startswith(".")
            or not filename.lower().endswith(".pdf")
            or not content.startswith(b"%PDF-")
        ):
            raise ValidationFailedError("Only valid PDF files are accepted.")

        run_id = uuid.uuid4().hex[:12]
        pdf_path = self._artifacts.write_pdf(run_id, filename, content)
        return self._repo.create(
            run_id=run_id,
            filename=filename,
            pdf_path=pdf_path,
            message=UPLOADED_MESSAGE,
        )

    def get_run(self, run_id: str) -> RunDetail:
        rec = self._repo.get(run_id)
        if rec is None:
            raise NotFoundError("Run not found.")
        if rec.status != "completed" or not rec.findings_path:
            return RunDetail(record=rec)
        findings = self._artifacts.read_json(rec.findings_path)
        if findings is None:
            return RunDetail(record=rec)
        bundle = self._artifacts.read_json(rec.bundle_path)
        report = self._artifacts.read_json(rec.report_path)
        return RunDetail(record=rec, findings=findings, bundle=bundle, conversion_report=report)

    def get_pdf(self, run_id: str) -> tuple[Path, str]:
        rec = self._repo.get(run_id)
        if rec is None:
            raise NotFoundError("PDF not found.")
        safe_path = self._artifacts.resolve_safe_path(rec.pdf_path)
        if not safe_path.exists():
            raise NotFoundError("PDF not found.")
        return safe_path, rec.filename

    def start_run(self, run_id: str) -> RunRecord:
        existing = self._repo.get(run_id)
        if existing is None:
            raise NotFoundError("Run not found.")
        if existing.status == "processing":
            raise ConflictError("Extraction already running.")
        safe_pdf = self._artifacts.resolve_safe_path(existing.pdf_path)
        if not safe_pdf.exists():
            raise NotFoundError("Stored PDF file missing.")

        with self._admission_lock:
            if self._admitted >= self._max_admitted:
                raise RunUnavailableError("run_queue_full")
            message = PROCESSING_MESSAGE if self._admitted < self._max_workers else QUEUED_MESSAGE
            started = self._repo.mark_processing(run_id, message=message)
            if started is None:
                raise ConflictError("Extraction already running.")

            self._admitted += 1
            try:
                self._executor.submit(self._run_background, started, safe_pdf.parent)
            except RuntimeError as exc:
                self._admitted -= 1
                self._repo.mark_failed(run_id, error="run_worker_unavailable")
                raise RunUnavailableError("run_worker_unavailable") from exc
        return started

    def _run_background(self, rec: RunRecord, session_dir: Path) -> None:
        def on_progress(msg: str) -> None:
            if self._progress_sink is not None:
                self._progress_sink(f"[{rec.run_id}] {msg}")
            self._repo.update_message(rec.run_id, f"{PROCESSING_MESSAGE} ({msg})")

        error_code = "extraction_failed"
        try:
            self._repo.update_message(rec.run_id, PROCESSING_MESSAGE)
            res = self._extractor.run(rec.pdf_path, session_dir, progress=on_progress)
            error_code = "invalid_run_output"
            self._complete_run(rec, res)
        except Exception as exc:  # noqa: BLE001 - convert worker failure into a persisted run state
            logger.error("run_failed run_id=%s code=%s type=%s", rec.run_id, error_code, type(exc).__name__)
            self._repo.mark_failed(rec.run_id, error=error_code)
        finally:
            with self._admission_lock:
                self._admitted -= 1

    def _complete_run(self, rec: RunRecord, res: ExtractionOutput) -> None:
        page_count: int | None = None
        findings_count: int | None = None
        parsed = self._artifacts.read_json(res.findings_path)
        if parsed is None:
            raise ValueError("Missing findings artifact")
        src = parsed.get("source")
        if isinstance(src, dict) and isinstance(src.get("page_count"), int):
            page_count = src["page_count"]
        findings_list = parsed.get("findings")
        if isinstance(findings_list, list):
            findings_count = len(findings_list)

        patient_id: str | None = None
        bundle_data = self._artifacts.read_json(res.bundle_path)
        if res.bundle_path is not None and bundle_data is None:
            raise ValueError("Missing bundle artifact")
        if res.report_path is not None and self._artifacts.read_json(res.report_path) is None:
            raise ValueError("Missing conversion report")
        if bundle_data is not None:
            pat = find_patient(bundle_resources(bundle_data))
            if pat is not None:
                patient_id = pat.id

        self._repo.mark_completed(
            rec.run_id,
            findings_path=res.findings_path,
            bundle_path=res.bundle_path,
            report_path=res.report_path,
            page_count=page_count,
            findings_count=findings_count,
            patient_id=patient_id,
        )
