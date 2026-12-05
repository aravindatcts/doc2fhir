"""Minimal FHIR R4 server client: $validate, transaction, single PUT."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx
from doc2fhir_contracts import ValidationMessage

FHIR_JSON = "application/fhir+json"


@dataclass
class ServerResponse:
    status_code: int
    body: dict[str, Any] | None
    text: str


class FhirClient:
    def __init__(self, base_url: str, *, timeout_s: float = 120.0) -> None:
        self.base_url = base_url.rstrip("/")
        self._http = httpx.Client(timeout=timeout_s, headers={"Accept": FHIR_JSON})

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


def operation_outcome_messages(oo: dict[str, Any]) -> list[ValidationMessage]:
    out: list[ValidationMessage] = []
    for issue in oo.get("issue", []):
        diag = issue.get("diagnostics") or issue.get("details", {}).get("text", "")
        out.append(
            ValidationMessage(
                severity=str(issue.get("severity", "error")),
                code=str(issue.get("code", "unknown")),
                diagnostics=str(diag),
                location=[str(x) for x in issue.get("location", issue.get("expression", []))],
            )
        )
    # HAPI returns a single "information: No issues detected" entry for clean resources.
    return [m for m in out if not (m.severity == "information" and "No issues detected" in m.diagnostics)]
