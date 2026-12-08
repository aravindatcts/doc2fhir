"""SOFA application service: deterministic daily SOFA reports over runs and FHIR server."""

from __future__ import annotations

from typing import Any, Literal

from doc2fhir_sofa import (
    BaselineMode,
    EvidenceSource,
    SofaGuideline,
    SofaIssue,
    SofaPatient,
    SofaReport,
    SofaServerSource,
    compute_sofa_report,
)

from doc2fhir_api.application.errors import ConflictError, NotFoundError
from doc2fhir_api.application.ports import ArtifactStore, FhirTimelinePort, RunRepository
from doc2fhir_api.domain.timeline_builder import bundle_resources, find_patient, merge_runs
from doc2fhir_api.domain.timeline_models import RunInput, ServerSnapshot, TimelinePatient

ApiSofaSource = Literal["combined", "server"]


def _to_sofa_patient(patient: TimelinePatient | None, fallback_id: str | None = None) -> SofaPatient | None:
    if patient is not None:
        return SofaPatient(
            id=patient.id,
            mrn=patient.mrn,
            name=patient.name,
            birth_date=patient.birth_date,
        )
    if fallback_id is not None:
        return SofaPatient(id=fallback_id)
    return None


def _to_server_source(snap: ServerSnapshot) -> SofaServerSource:
    return SofaServerSource(
        status=snap.status,
        base_url=snap.base_url,
        resources=len(snap.resources),
        truncated=snap.truncated,
        error=snap.error,
        fetched_at=snap.fetched_at,
    )


def _map_server_issues(snap: ServerSnapshot) -> list[SofaIssue]:
    out: list[SofaIssue] = []
    for item in snap.issues:
        severity: Literal["info", "warning", "error"] = (
            "error" if item.code == "fhir_server_unavailable" else "warning"
        )
        out.append(
            SofaIssue(
                severity=severity,
                code=item.code,
                message=item.message,
                resource=item.resource,
            )
        )
    return out


def _resource_key(res: dict[str, Any]) -> str | None:
    rtype = res.get("resourceType")
    rid = res.get("id")
    if isinstance(rtype, str) and isinstance(rid, str) and rid:
        return f"{rtype}/{rid}"
    return None


def _combine_resources(
    run_resources: list[dict[str, Any]],
    server_resources: list[dict[str, Any]],
    *,
    source: ApiSofaSource,
) -> list[tuple[dict[str, Any], EvidenceSource]]:
    if source == "server":
        return [(res, "fhir_server") for res in server_resources]

    tagged: list[tuple[dict[str, Any], EvidenceSource]] = []
    seen_keys: set[str] = set()
    for res in run_resources:
        key = _resource_key(res)
        if key is not None:
            if key in seen_keys:
                continue
            seen_keys.add(key)
        tagged.append((res, "run"))
    for res in server_resources:
        key = _resource_key(res)
        if key is not None and key in seen_keys:
            continue
        if key is not None:
            seen_keys.add(key)
        tagged.append((res, "fhir_server"))
    return tagged


class SofaService:
    """Computes deterministic daily SOFA reports for runs and patients."""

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

    def get_run_sofa(
        self,
        run_id: str,
        *,
        guideline: SofaGuideline = "sofa-1996-sepsis3",
        source: ApiSofaSource = "combined",
        baseline: BaselineMode = "first_day",
        allow_spo2_fallback: bool = False,
        assume_room_air_fio2: bool = False,
        refresh: bool = False,
    ) -> SofaReport:
        rec = self._repo.get(run_id)
        if rec is None:
            raise NotFoundError("Run not found.")
        if rec.status != "completed":
            raise ConflictError(f"Run is {rec.status}; SOFA scoring is available once it has completed.")
        bundle = self._artifacts.read_json(rec.bundle_path)
        if bundle is None:
            raise NotFoundError("FHIR bundle not found for run.")

        run_resources = bundle_resources(bundle)
        patient = find_patient(run_resources)
        snap = self._fhir_source.snapshot(patient, refresh=refresh)
        return self._build_report(
            run_resources=run_resources,
            snap=snap,
            patient=_to_sofa_patient(patient, fallback_id=rec.patient_id),
            guideline=guideline,
            source=source,
            baseline=baseline,
            allow_spo2_fallback=allow_spo2_fallback,
            assume_room_air_fio2=assume_room_air_fio2,
        )

    def get_patient_sofa(
        self,
        patient_id: str,
        *,
        guideline: SofaGuideline = "sofa-1996-sepsis3",
        source: ApiSofaSource = "combined",
        baseline: BaselineMode = "first_day",
        allow_spo2_fallback: bool = False,
        assume_room_air_fio2: bool = False,
        refresh: bool = False,
    ) -> SofaReport:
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

        run_resources: list[dict[str, Any]] = []
        patient: TimelinePatient | None = None
        extra_issues: list[SofaIssue] = []

        if inputs:
            merged_bundle, _findings, _refs, merge_issues = merge_runs(inputs)
            run_resources = bundle_resources(merged_bundle)
            patient = find_patient(run_resources)
            for item in merge_issues:
                extra_issues.append(
                    SofaIssue(
                        severity="warning",
                        code=item.code,
                        message=item.message,
                        resource=item.resource,
                    )
                )
        elif source == "combined":
            raise NotFoundError("No completed run for this patient.")

        query_patient = patient or TimelinePatient(id=patient_id)
        snap = self._fhir_source.snapshot(query_patient, refresh=refresh)
        if not inputs and snap.status == "disabled":
            raise NotFoundError("No completed run for this patient and FHIR server is disabled.")

        return self._build_report(
            run_resources=run_resources,
            snap=snap,
            patient=_to_sofa_patient(patient, fallback_id=patient_id),
            guideline=guideline,
            source=source,
            baseline=baseline,
            allow_spo2_fallback=allow_spo2_fallback,
            assume_room_air_fio2=assume_room_air_fio2,
            extra_issues=extra_issues,
        )

    def _build_report(
        self,
        *,
        run_resources: list[dict[str, Any]],
        snap: ServerSnapshot,
        patient: SofaPatient | None,
        guideline: SofaGuideline,
        source: ApiSofaSource,
        baseline: BaselineMode,
        allow_spo2_fallback: bool,
        assume_room_air_fio2: bool,
        extra_issues: list[SofaIssue] | None = None,
    ) -> SofaReport:
        issues: list[SofaIssue] = [*(extra_issues or []), *_map_server_issues(snap)]
        if source == "server" and snap.status == "disabled":
            issues.append(
                SofaIssue(
                    severity="warning",
                    code="fhir_server_disabled",
                    message=(
                        "FHIR server integration is disabled; switch source to 'combined' "
                        "or configure DOC2FHIR_FHIR_SERVER to query the FHIR server."
                    ),
                )
            )
        tagged = _combine_resources(run_resources, snap.resources, source=source)
        return compute_sofa_report(
            tagged,
            guideline=guideline,
            baseline_mode=baseline,
            source_mode=source,
            allow_spo2_fallback=allow_spo2_fallback,
            assume_room_air_fio2=assume_room_air_fio2,
            fhir_server=_to_server_source(snap),
            patient_override=patient,
            extra_issues=issues,
        )
