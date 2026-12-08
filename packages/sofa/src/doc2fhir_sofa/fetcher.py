"""Read-only FHIR R4 server fetcher for deterministic daily SOFA scoring.

Strict ADR 0005 contract: this module issues strictly HTTP ``GET`` requests via
``FhirClient.read`` and ``FhirClient.search`` — it never writes, updates, or deletes
resources on the shared FHIR server.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import httpx
from doc2fhir_fhir.client import FhirClient, FhirServerError

from doc2fhir_sofa.aggregator import compute_sofa_report
from doc2fhir_sofa.models import (
    BaselineMode,
    EvidenceSource,
    SofaGuideline,
    SofaIssue,
    SofaPatient,
    SofaReport,
    SofaServerSource,
)

SOFA_FHIR_RESOURCE_TYPES: tuple[str, ...] = (
    "Observation",
    "MedicationAdministration",
    "Procedure",
)


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def validate_fhir_base_url(base_url: str) -> str:
    """Validate that a FHIR server base URL uses http(s) with a non-empty host."""
    cleaned = base_url.strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"Invalid FHIR server URL {base_url!r}: expected http(s)://<host>/...")
    return cleaned


def fetch_patient_sofa_resources(
    base_url: str,
    patient_id: str,
    *,
    timeout_s: float = 15.0,
    max_resources_per_type: int = 1000,
    transport: httpx.BaseTransport | None = None,
) -> tuple[list[dict[str, Any]], SofaServerSource, list[SofaIssue]]:
    """Fetch a patient's SOFA-relevant FHIR R4 resources read-only (GET only)."""
    clean_url = validate_fhir_base_url(base_url)
    clean_patient_id = patient_id.strip()
    if not clean_patient_id:
        raise ValueError("patient_id must be a non-empty string")
    fetched_at = _utc_now()
    issues: list[SofaIssue] = []

    try:
        with FhirClient(clean_url, timeout_s=timeout_s, transport=transport) as client:
            patient_res = client.read("Patient", clean_patient_id)
            if patient_res is None:
                issues.append(
                    SofaIssue(
                        severity="warning",
                        code="patient_not_on_server",
                        message=f"Patient/{clean_patient_id} was not found on {clean_url}.",
                    )
                )
                return (
                    [],
                    SofaServerSource(
                        status="patient_not_on_server",
                        base_url=clean_url,
                        resources=0,
                        truncated=False,
                        fetched_at=fetched_at,
                    ),
                    issues,
                )

            resources: list[dict[str, Any]] = [patient_res]
            truncated = False
            for rtype in SOFA_FHIR_RESOURCE_TYPES:
                found, was_truncated = client.search(
                    rtype,
                    {"patient": f"Patient/{clean_patient_id}", "_count": "200"},
                    max_resources=max_resources_per_type,
                )
                resources.extend(found)
                if was_truncated:
                    truncated = True
                    issues.append(
                        SofaIssue(
                            severity="warning",
                            code="fhir_search_truncated",
                            message=(
                                f"FHIR server search for {rtype} reached max_resources="
                                f"{max_resources_per_type}; daily SOFA scores may be incomplete."
                            ),
                        )
                    )

            return (
                resources,
                SofaServerSource(
                    status="ok",
                    base_url=clean_url,
                    resources=len(resources),
                    truncated=truncated,
                    fetched_at=fetched_at,
                ),
                issues,
            )
    except (httpx.HTTPError, FhirServerError) as exc:
        err_msg = str(exc)
        issues.append(
            SofaIssue(
                severity="error",
                code="fhir_server_unavailable",
                message=f"Could not read Patient/{clean_patient_id} from {clean_url}: {err_msg}",
            )
        )
        return (
            [],
            SofaServerSource(
                status="unavailable",
                base_url=clean_url,
                resources=0,
                truncated=False,
                error=err_msg,
                fetched_at=fetched_at,
            ),
            issues,
        )


def compute_sofa_from_server(
    base_url: str,
    patient_id: str,
    *,
    guideline: SofaGuideline = "sofa-1996-sepsis3",
    baseline_mode: BaselineMode = "first_day",
    allow_spo2_fallback: bool = False,
    assume_room_air_fio2: bool = False,
    timeout_s: float = 15.0,
    max_resources_per_type: int = 1000,
    transport: httpx.BaseTransport | None = None,
    computed_at: str | None = None,
) -> SofaReport:
    """Fetch a patient read-only from a FHIR R4 server and compute a daily SOFA report."""
    resources, server_source, fetch_issues = fetch_patient_sofa_resources(
        base_url,
        patient_id,
        timeout_s=timeout_s,
        max_resources_per_type=max_resources_per_type,
        transport=transport,
    )
    tagged: list[tuple[dict[str, Any], EvidenceSource]] = [(res, "fhir_server") for res in resources]
    return compute_sofa_report(
        tagged,
        guideline=guideline,
        baseline_mode=baseline_mode,
        source_mode="server",
        allow_spo2_fallback=allow_spo2_fallback,
        assume_room_air_fio2=assume_room_air_fio2,
        fhir_server=server_source,
        patient_override=SofaPatient(id=patient_id.strip()),
        extra_issues=fetch_issues,
        computed_at=computed_at,
    )
