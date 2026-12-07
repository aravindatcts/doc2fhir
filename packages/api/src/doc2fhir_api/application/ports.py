"""Ports owned by the application layer and implemented by infrastructure adapters."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

from doc2fhir_api.domain.summary_verifier import SummaryLLM
from doc2fhir_api.domain.timeline_models import ServerSnapshot, TimelinePatient

RunStatus = Literal["uploaded", "processing", "completed", "failed"]
ProgressCallback = Callable[[str], None]


@dataclass(frozen=True)
class RunRecord:
    run_id: str
    filename: str
    status: RunStatus
    message: str
    pdf_path: Path
    created_at: str
    updated_at: str
    error: str | None = None
    page_count: int | None = None
    findings_count: int | None = None
    patient_id: str | None = None
    findings_path: Path | None = None
    bundle_path: Path | None = None
    report_path: Path | None = None


@dataclass(frozen=True)
class ExtractionOutput:
    findings_path: Path
    bundle_path: Path | None = None
    report_path: Path | None = None


class RunRepository(Protocol):
    def recover_orphaned_runs(self) -> int: ...

    def create(self, *, run_id: str, filename: str, pdf_path: Path, message: str) -> RunRecord: ...

    def get(self, run_id: str) -> RunRecord | None: ...

    def list_all(self, *, limit: int | None = None, offset: int = 0) -> list[RunRecord]: ...

    def count_all(self) -> int: ...

    def list_completed_for_patient(self, patient_id: str) -> list[RunRecord]: ...

    def mark_processing(self, run_id: str, *, message: str) -> RunRecord | None: ...

    def update_message(self, run_id: str, message: str) -> None: ...

    def mark_completed(
        self,
        run_id: str,
        *,
        findings_path: Path,
        bundle_path: Path | None,
        report_path: Path | None,
        page_count: int | None,
        findings_count: int | None,
        patient_id: str | None = None,
    ) -> None: ...

    def mark_failed(self, run_id: str, *, error: str) -> None: ...


class ArtifactStore(Protocol):
    def resolve_safe_path(self, path: Path) -> Path: ...

    def write_pdf(self, run_id: str, filename: str, content: bytes) -> Path: ...

    def read_json(self, path: Path | None) -> dict[str, Any] | None: ...

    def summary_path(self, pdf_path: Path) -> Path: ...

    def read_text(self, path: Path) -> str: ...

    def write_text(self, path: Path, text: str) -> None: ...


class ExtractionPort(Protocol):
    def run(
        self, pdf_path: Path, out_dir: Path, *, progress: ProgressCallback | None = None
    ) -> ExtractionOutput: ...


class FhirTimelinePort(Protocol):
    def snapshot(self, patient: TimelinePatient | None, *, refresh: bool = False) -> ServerSnapshot: ...


class SummaryLlmPort(Protocol):
    @property
    def model_name(self) -> str: ...

    def build(self) -> SummaryLLM: ...
