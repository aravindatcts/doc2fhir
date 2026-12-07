"""Read-only fetch of a patient's resources from a FHIR server for the timeline. Never writes or deletes.

The patient is looked up by the run's own Patient id (doc2fhir ids are deterministic and loaded with PUT, so a
run loaded with `doc2fhir-fhir load` has the same id on the server). Other server patients with the same MRN
are reported, not merged (decision 0003): the same MRN under another id may be a different system's record.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import httpx
from doc2fhir_fhir.citations import ID_MRN
from doc2fhir_fhir.client import FhirClient, FhirServerError

from doc2fhir_api.timeline import SERVER_TYPES, ServerSnapshot, TimelineIssue, TimelinePatient

DEFAULT_TIMEOUT_S = 10.0
DEFAULT_MAX_PER_TYPE = 1000
PAGE_SIZE = "200"
MAX_PARALLEL = 5  # concurrent searches per timeline (one per resource type)


def fetch_patient_resources(
    base_url: str,
    patient: TimelinePatient,
    *,
    types: Sequence[str] = SERVER_TYPES,
    max_per_type: int = DEFAULT_MAX_PER_TYPE,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    transport: httpx.BaseTransport | None = None,
) -> ServerSnapshot:
    issues: list[TimelineIssue] = []
    try:
        with FhirClient(base_url, timeout_s=timeout_s, transport=transport) as client:
            if patient.mrn:
                same_mrn, _ = client.search(
                    "Patient",
                    {"identifier": f"{ID_MRN}|{patient.mrn}", "_count": PAGE_SIZE},
                    max_resources=50,
                )
                others = sorted(str(p.get("id")) for p in same_mrn if p.get("id") != patient.id)
                if others:
                    issues.append(
                        TimelineIssue(
                            code="same_mrn_other_patient_on_server",
                            message=(
                                "The FHIR server has other Patient records with this MRN "
                                f"({', '.join(others)}); their resources are not merged into this timeline."
                            ),
                            resource=f"Patient/{patient.id}",
                        )
                    )
            if client.read("Patient", patient.id) is None:
                return ServerSnapshot(status="patient_not_on_server", base_url=client.base_url, issues=issues)

            resources = []
            truncated = False

            def one(rtype: str) -> tuple[list[dict[str, Any]], bool]:
                return client.search(
                    rtype, {"patient": patient.id, "_count": PAGE_SIZE}, max_resources=max_per_type
                )

            # the types are searched in parallel; results keep the type order, so the output is the same
            with ThreadPoolExecutor(max_workers=MAX_PARALLEL) as pool:
                results = list(pool.map(one, types))
            for rtype, (found, cut) in zip(types, results, strict=True):
                resources.extend(found)
                if cut:
                    truncated = True
                    issues.append(
                        TimelineIssue(
                            code="server_results_truncated",
                            message=(
                                f"The FHIR server has more than {max_per_type} {rtype} resources for this "
                                f"patient; only the first {max_per_type} are shown."
                            ),
                        )
                    )
            return ServerSnapshot(
                status="ok",
                base_url=client.base_url,
                resources=resources,
                truncated=truncated,
                issues=issues,
                fetched_at=_now(),
            )
    except (httpx.HTTPError, FhirServerError) as exc:
        return ServerSnapshot(
            status="unavailable",
            base_url=base_url.rstrip("/"),
            error=f"{type(exc).__name__}: {str(exc)[:300]}",
            issues=[
                *issues,
                TimelineIssue(
                    code="fhir_server_unavailable",
                    message="The FHIR server could not be read; the timeline shows the run's bundle only.",
                ),
            ],
        )


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class ServerCache:
    """Short-lived cache of server reads per (server, patient), so switching views does not re-read the
    server. `refresh=True` reads again. Only successful reads are kept."""

    def __init__(self, ttl_s: float = 60.0) -> None:
        self.ttl_s = ttl_s
        self._lock = threading.Lock()
        self._items: dict[tuple[str, str], tuple[float, ServerSnapshot]] = {}

    def get_or_fetch(
        self,
        base_url: str,
        patient: TimelinePatient,
        *,
        refresh: bool = False,
        transport: httpx.BaseTransport | None = None,
    ) -> ServerSnapshot:
        key = (base_url.rstrip("/"), patient.id)
        now = time.monotonic()
        if not refresh and self.ttl_s > 0:
            with self._lock:
                hit = self._items.get(key)
            if hit and now - hit[0] < self.ttl_s:
                return replace(hit[1], cached=True)
        snap = fetch_patient_resources(base_url, patient, transport=transport)
        if snap.status == "ok":
            with self._lock:
                self._items[key] = (now, snap)
        return snap
