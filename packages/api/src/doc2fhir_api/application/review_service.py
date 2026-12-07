"""Review laboratory findings against a specific extraction and export an offline bundle."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from doc2fhir_contracts import (
    ConversionReport,
    Finding,
    FindingKind,
    FindingsDocument,
    FindingStatus,
    GroundingStatus,
)
from doc2fhir_fhir.loader import convert_and_load

from doc2fhir_api.application.errors import ConflictError, NotFoundError, ValidationFailedError
from doc2fhir_api.application.ports import ArtifactStore, RunRepository

ReviewDisposition = Literal["accept", "reject"]


@dataclass(frozen=True)
class ReviewDecision:
    revision: int
    finding_id: str
    decision: ReviewDisposition
    reason: str
    decided_at: str


class ReviewRepository(Protocol):
    def list_decisions(self, run_id: str, findings_revision: str) -> list[ReviewDecision]: ...

    def record_decision(
        self,
        run_id: str,
        findings_revision: str,
        revision: int,
        finding_id: str,
        decision: ReviewDisposition,
        reason: str,
    ) -> None: ...


@dataclass(frozen=True)
class ReviewItem:
    finding_id: str
    can_accept: bool
    decision: ReviewDecision | None


@dataclass(frozen=True)
class ReviewState:
    findings_revision: str
    revision: int
    items: list[ReviewItem]


def _reviewable(finding: Finding) -> bool:
    return finding.kind == FindingKind.LAB and finding.status == FindingStatus.NEEDS_REVIEW


def _can_accept(finding: Finding) -> bool:
    return (
        finding.status_reason in {"llm_only", "ocr_source_requires_review"}
        and finding.code is not None
        and finding.unit_ucum is not None
        and finding.value is not None
        and all(c.grounding_status == GroundingStatus.EXACT and c.bboxes for c in finding.citations)
    )


class ReviewService:
    def __init__(self, runs: RunRepository, artifacts: ArtifactStore, decisions: ReviewRepository) -> None:
        self._runs = runs
        self._artifacts = artifacts
        self._decisions = decisions

    def _load(self, run_id: str) -> tuple[str, FindingsDocument]:
        run = self._runs.get(run_id)
        if run is None:
            raise NotFoundError("Run not found.")
        if run.status != "completed" or run.findings_path is None:
            raise ConflictError("A completed extraction is required for review.")
        raw = self._artifacts.read_text(run.findings_path)
        revision = hashlib.sha256(raw.encode()).hexdigest()
        return revision, FindingsDocument.model_validate_json(raw)

    def _state(self, run_id: str, revision: str, doc: FindingsDocument) -> ReviewState:
        decisions = self._decisions.list_decisions(run_id, revision)
        by_finding = {d.finding_id: d for d in decisions}
        return ReviewState(
            revision,
            decisions[-1].revision if decisions else 0,
            [
                ReviewItem(f.finding_id, _can_accept(f), by_finding.get(f.finding_id))
                for f in doc.findings
                if _reviewable(f)
            ],
        )

    def get(self, run_id: str) -> ReviewState:
        return self._state(run_id, *self._load(run_id))

    def decide(
        self,
        run_id: str,
        findings_revision: str,
        revision: int,
        finding_id: str,
        decision: ReviewDisposition,
        reason: str,
    ) -> ReviewState:
        actual, doc = self._load(run_id)
        if findings_revision != actual:
            raise ConflictError("The extraction changed. Reload the review before saving.")
        finding = next((f for f in doc.findings if f.finding_id == finding_id and _reviewable(f)), None)
        if finding is None:
            raise NotFoundError("Reviewable laboratory finding not found.")
        if decision == "accept" and not _can_accept(finding):
            raise ValidationFailedError("This finding cannot be accepted for export.")
        self._decisions.record_decision(run_id, actual, revision, finding_id, decision, reason)
        return self._state(run_id, actual, doc)

    def export(
        self,
        run_id: str,
        findings_revision: str,
        revision: int,
    ) -> tuple[dict[str, Any], ConversionReport]:
        actual, doc = self._load(run_id)
        decisions = self._decisions.list_decisions(run_id, actual)
        if actual != findings_revision or (decisions[-1].revision if decisions else 0) != revision:
            raise ConflictError("The review changed. Reload it before exporting.")
        by_finding = {d.finding_id: d for d in decisions}
        findings = []
        for f in doc.findings:
            decision = by_finding.get(f.finding_id)
            if decision is not None and _reviewable(f):
                if decision.decision == "reject":
                    f = f.model_copy(
                        update={"status": FindingStatus.REJECTED, "status_reason": "reviewer_rejected"}
                    )
                elif _can_accept(f):
                    f = f.model_copy(update={"status": FindingStatus.ACCEPTED, "status_reason": None})
            findings.append(f)
        reviewed = doc.model_copy(update={"findings": findings})
        timestamp = decisions[-1].decided_at if decisions else doc.extracted_at
        report, bundle = convert_and_load(reviewed, client=None, converted_at=timestamp)
        return bundle, report
