"""Minimal FHIR R4 server client: $validate, transaction, single PUT, and read-only read/search."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx
from doc2fhir_contracts import ValidationMessage, ValidationSeverity

DEFAULT_SERVER = "http://localhost:8080/fhir"
FHIR_JSON = "application/fhir+json"


@dataclass
class ServerResponse:
    status_code: int
    body: dict[str, Any] | None
    text: str


class FhirClient:
    def __init__(
        self, base_url: str, *, timeout_s: float = 120.0, transport: httpx.BaseTransport | None = None
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._http = httpx.Client(timeout=timeout_s, headers={"Accept": FHIR_JSON}, transport=transport)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> FhirClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _send(self, method: str, path: str, body: dict[str, Any] | None = None) -> ServerResponse:
        resp = self._http.request(
            method,
            f"{self.base_url}/{path.lstrip('/')}",
            json=body,
            headers={"Content-Type": FHIR_JSON} if body is not None else None,
        )
        try:
            parsed = resp.json()
        except ValueError:
            parsed = None
        return ServerResponse(resp.status_code, parsed if isinstance(parsed, dict) else None, resp.text)

    def validate(self, resource: dict[str, Any]) -> list[ValidationMessage]:
        """Run $validate and return ALL issues (errors, warnings and information), never only errors."""
        r = self._send("POST", f"{resource['resourceType']}/$validate", resource)
        if r.body is None or r.body.get("resourceType") != "OperationOutcome":
            return [
                ValidationMessage(
                    severity="error",
                    code="validator-unavailable",
                    diagnostics=f"HTTP {r.status_code}: {r.text[:300]}",
                )
            ]
        return operation_outcome_messages(r.body)

    def transaction(self, bundle: dict[str, Any]) -> ServerResponse:
        return self._send("POST", "", bundle)

    def put(self, resource: dict[str, Any]) -> ServerResponse:
        return self._send("PUT", f"{resource['resourceType']}/{resource['id']}", resource)

    def read(self, resource_type: str, resource_id: str) -> dict[str, Any] | None:
        """GET one resource; None when the server says 404 or 410. Other errors raise FhirServerError."""
        r = self._send("GET", f"{resource_type}/{resource_id}")
        if r.status_code in (404, 410):
            return None
        if r.status_code >= 300 or r.body is None:
            raise FhirServerError(f"GET {resource_type}/{resource_id}: HTTP {r.status_code}: {r.text[:300]}")
        return r.body

    def search(
        self, resource_type: str, params: dict[str, str], *, max_resources: int = 1000
    ) -> tuple[list[dict[str, Any]], bool]:
        """Read-only search following `next` links on this server only.

        Returns (resources, truncated): truncated is True when more results existed beyond `max_resources`."""
        out: list[dict[str, Any]] = []
        resp = self._http.get(f"{self.base_url}/{resource_type}", params=params)
        while True:
            body = _search_body(resp, resource_type)
            for entry in body.get("entry", []):
                res = entry.get("resource")
                mode = entry.get("search", {}).get("mode", "match")
                if isinstance(res, dict) and mode == "match":
                    if len(out) >= max_resources:
                        return out, True
                    out.append(res)
            nxt = next(
                (link.get("url") for link in body.get("link", []) if link.get("relation") == "next"), None
            )
            if not nxt:
                return out, False
            if len(out) >= max_resources:
                return out, True
            if not str(nxt).startswith(self.base_url):
                raise FhirServerError(f"next link leaves {self.base_url}: {nxt}")
            resp = self._http.get(str(nxt))


class FhirServerError(RuntimeError):
    """The FHIR server answered a read with an error or a body that is not FHIR JSON."""


def _search_body(resp: httpx.Response, resource_type: str) -> dict[str, Any]:
    if resp.status_code >= 300:
        raise FhirServerError(f"search {resource_type}: HTTP {resp.status_code}: {resp.text[:300]}")
    try:
        body = resp.json()
    except ValueError as exc:
        raise FhirServerError(f"search {resource_type}: response is not JSON") from exc
    if not isinstance(body, dict) or body.get("resourceType") != "Bundle":
        raise FhirServerError(f"search {resource_type}: response is not a Bundle")
    return body


def _parse_severity(raw: object) -> ValidationSeverity:
    match str(raw):
        case "fatal":
            return "fatal"
        case "error":
            return "error"
        case "warning":
            return "warning"
        case "information":
            return "information"
        case _:
            return "error"


def operation_outcome_messages(oo: dict[str, Any]) -> list[ValidationMessage]:
    out: list[ValidationMessage] = []
    for issue in oo.get("issue", []):
        diag = issue.get("diagnostics") or issue.get("details", {}).get("text", "")
        out.append(
            ValidationMessage(
                severity=_parse_severity(issue.get("severity", "error")),
                code=str(issue.get("code", "unknown")),
                diagnostics=str(diag),
                location=[str(x) for x in issue.get("location", issue.get("expression", []))],
            )
        )
    # HAPI returns a single "information: No issues detected" entry for clean resources.
    return [m for m in out if not (m.severity == "information" and "No issues detected" in m.diagnostics)]
