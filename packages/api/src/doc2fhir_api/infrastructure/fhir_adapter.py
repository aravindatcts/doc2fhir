"""Read-only FHIR server adapter with bounded LRU+TTL caching for patient timelines."""

from __future__ import annotations

import logging
import threading
import time
import urllib.parse
from collections import OrderedDict
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import httpx
from doc2fhir_fhir.citations import ID_MRN
from doc2fhir_fhir.client import FhirClient, FhirServerError

from doc2fhir_api.domain.timeline_models import (
    SERVER_TYPES,
    ServerSnapshot,
    TimelineIssue,
    TimelinePatient,
)

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_S = 10.0
DEFAULT_MAX_PER_TYPE = 1000
DEFAULT_CACHE_MAX_ENTRIES = 128
PAGE_SIZE = "200"
MAX_PARALLEL = 5


def _validate_http_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Unsupported FHIR server URL (expected http/https with host): {url!r}")
    return url.rstrip("/")


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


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
        clean_url = _validate_http_url(base_url)
        with FhirClient(clean_url, timeout_s=timeout_s, transport=transport) as client:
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

            resources: list[dict[str, Any]] = []
            truncated = False

            def one(rtype: str) -> tuple[list[dict[str, Any]], bool]:
                return client.search(
                    rtype, {"patient": patient.id, "_count": PAGE_SIZE}, max_resources=max_per_type
                )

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
    except FhirServerError as exc:
        logger.warning("FHIR server protocol error for patient=%s: %s", patient.id, exc)
        return ServerSnapshot(
            status="unavailable",
            base_url=base_url.rstrip("/"),
            error=f"{type(exc).__name__}: {str(exc)[:200]}",
            issues=[
                *issues,
                TimelineIssue(
                    code="fhir_server_unavailable",
                    message="The FHIR server could not be read; the timeline shows the run's bundle only.",
                ),
            ],
        )
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("FHIR server read failed for patient=%s: %s: %s", patient.id, type(exc).__name__, exc)
        return ServerSnapshot(
            status="unavailable",
            base_url=base_url.rstrip("/"),
            error=f"{type(exc).__name__}: FHIR server request failed.",
            issues=[
                *issues,
                TimelineIssue(
                    code="fhir_server_unavailable",
                    message="The FHIR server could not be read; the timeline shows the run's bundle only.",
                ),
            ],
        )


class ServerCache:
    """Bounded LRU+TTL cache of server reads per `(server, patient)`."""

    def __init__(self, ttl_s: float = 60.0, *, max_entries: int = DEFAULT_CACHE_MAX_ENTRIES) -> None:
        self.ttl_s = ttl_s
        self.max_entries = max(1, max_entries)
        self._lock = threading.Lock()
        self._items: OrderedDict[tuple[str, str], tuple[float, ServerSnapshot]] = OrderedDict()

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
                if hit is not None:
                    if now - hit[0] < self.ttl_s:
                        self._items.move_to_end(key)
                        return replace(hit[1], cached=True)
                    self._items.pop(key, None)
        snap = fetch_patient_resources(base_url, patient, transport=transport)
        if snap.status == "ok" and self.ttl_s > 0:
            with self._lock:
                self._items[key] = (time.monotonic(), snap)
                self._items.move_to_end(key)
                while len(self._items) > self.max_entries:
                    self._items.popitem(last=False)
        return snap


class FhirTimelineAdapter:
    """Implements `FhirTimelinePort` using `ServerCache` and optional base URL."""

    def __init__(
        self,
        *,
        base_url: str | None,
        cache: ServerCache,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._base_url = base_url
        self._cache = cache
        self._transport = transport

    def snapshot(self, patient: TimelinePatient | None, *, refresh: bool = False) -> ServerSnapshot:
        if self._base_url is None:
            return ServerSnapshot(status="disabled")
        if patient is None:
            return ServerSnapshot(status="not_queried", base_url=self._base_url.rstrip("/"))
        return self._cache.get_or_fetch(self._base_url, patient, refresh=refresh, transport=self._transport)
