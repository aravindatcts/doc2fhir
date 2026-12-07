"""Clinical-course summary application service (ADR 0008)."""

from __future__ import annotations

import hashlib
import threading

from pydantic import BaseModel, ValidationError

from doc2fhir_api.application.errors import ConflictError, NotFoundError
from doc2fhir_api.application.ports import ArtifactStore, RunRecord, RunRepository, SummaryLlmPort
from doc2fhir_api.application.timeline_service import TimelineService
from doc2fhir_api.domain.summary_verifier import ClinicalSummary, summarize


class StoredSummary(BaseModel):
    verifier: int
    source_revision: str
    summary: ClinicalSummary


VERIFIER_VERSION = 2


class SummaryService:
    """Retrieves or generates verified clinical-course summaries with per-run concurrency protection."""

    def __init__(
        self,
        *,
        repo: RunRepository,
        artifacts: ArtifactStore,
        timelines: TimelineService,
        llm_port: SummaryLlmPort,
    ) -> None:
        self._repo = repo
        self._artifacts = artifacts
        self._timelines = timelines
        self._llm_port = llm_port
        self._running: set[str] = set()
        self._lock = threading.Lock()

    def _source_revision(self, rec: RunRecord) -> str:
        digest = hashlib.sha256()
        for artifact in (rec.bundle_path, rec.findings_path):
            digest.update(
                hashlib.sha256(self._artifacts.read_text(artifact).encode()).digest() if artifact else b""
            )
        return digest.hexdigest()

    def get_summary(self, run_id: str) -> ClinicalSummary:
        rec = self._repo.get(run_id)
        if rec is None:
            raise NotFoundError("Run not found.")
        path = self._artifacts.summary_path(rec.pdf_path)
        if rec.status != "completed" or not path.exists():
            raise NotFoundError("No summary yet.")
        try:
            stored = StoredSummary.model_validate_json(self._artifacts.read_text(path))
            if stored.verifier == VERIFIER_VERSION and stored.source_revision == self._source_revision(rec):
                return stored.summary
        except (ValidationError, FileNotFoundError):
            pass
        raise NotFoundError("Generate a new summary for this extraction.")

    def create_summary(self, run_id: str) -> ClinicalSummary:
        rec = self._repo.get(run_id)
        if rec is None:
            raise NotFoundError("Run not found.")
        path = self._artifacts.summary_path(rec.pdf_path)
        if rec.status != "completed":
            raise ConflictError("A completed extraction is required for a summary.")
        with self._lock:
            if run_id in self._running:
                raise ConflictError("Summary already running.")
            self._running.add(run_id)
        try:
            start_revision = self._source_revision(rec)
            timeline = self._timelines.get_run_timeline(run_id)
            llm = self._llm_port.build()
            result = summarize(timeline, llm, model=self._llm_port.model_name)
            latest = self._repo.get(run_id)
            if (
                latest is None
                or latest.status != "completed"
                or self._source_revision(latest) != start_revision
            ):
                raise ConflictError("The extraction changed. Generate the summary again.")
            if result.status != "model_error":
                saved = StoredSummary(
                    verifier=VERIFIER_VERSION, source_revision=start_revision, summary=result
                )
                self._artifacts.write_text(path, saved.model_dump_json(indent=2))
            return result
        finally:
            with self._lock:
                self._running.discard(run_id)
