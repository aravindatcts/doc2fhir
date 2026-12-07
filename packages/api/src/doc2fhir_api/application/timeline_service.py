"""Timeline application service: single-run and multi-document patient timelines."""

from __future__ import annotations

from doc2fhir_api.application.errors import ConflictError, NotFoundError
from doc2fhir_api.application.ports import ArtifactStore, FhirTimelinePort, RunRepository
from doc2fhir_api.domain.timeline_builder import (
    build_timeline,
    bundle_resources,
    find_patient,
    merge_runs,
)
from doc2fhir_api.domain.timeline_models import RunInput, RunRef, TimelineResponse


class TimelineService:
    """Builds single-run and cross-document patient timelines from stored runs + FHIR server."""

    def __init__(
        self,
        *,
        repo: RunRepository,
        artifacts: ArtifactStore,
        fhir_source: FhirTimelinePort,
    ) -> None:
        self._repo = repo
        self._artifacts = artifacts
        self._fhir_source = fhir_source

    def get_run_timeline(self, run_id: str, *, refresh: bool = False) -> TimelineResponse:
        rec = self._repo.get(run_id)
        if rec is None:
            raise NotFoundError("Run not found.")
        if rec.status != "completed":
            raise ConflictError(f"Run is {rec.status}; the timeline is available once it has completed.")
        bundle = self._artifacts.read_json(rec.bundle_path)
        if bundle is None:
            raise NotFoundError("FHIR bundle not found for run.")

        patient = find_patient(bundle_resources(bundle))
        server = self._fhir_source.snapshot(patient, refresh=refresh)
        findings = self._artifacts.read_json(rec.findings_path)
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

    def get_patient_timeline(self, patient_id: str, *, refresh: bool = False) -> TimelineResponse:
        inputs: list[RunInput] = []
        for rec in self._repo.list_completed_for_patient(patient_id):
            bundle = self._artifacts.read_json(rec.bundle_path)
            if bundle is None:
                continue
            p = find_patient(bundle_resources(bundle))
            if p is None or p.id != patient_id:
                continue
            inputs.append(
                RunInput(
                    rec.run_id,
                    rec.created_at,
                    bundle,
                    self._artifacts.read_json(rec.findings_path),
                    rec.filename,
                )
            )
        if not inputs:
            raise NotFoundError("No completed run for this patient.")

        bundle, findings, refs, merge_issues = merge_runs(inputs)
        patient = find_patient(bundle_resources(bundle))
        server = self._fhir_source.snapshot(patient, refresh=refresh)
        timeline = build_timeline(f"patient:{patient_id}", bundle, server, findings)
        timeline.runs = refs
        timeline.issues = [*merge_issues, *timeline.issues]
        return timeline
