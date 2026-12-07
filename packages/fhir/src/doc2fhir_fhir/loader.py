"""Convert -> validate -> hold back failures -> load -> conversion report.

Failure handling (nothing is dropped silently):
- A resource with a validation error (fatal/error) is HELD_BACK; warnings are kept in the report.
- Anything that depends on a held-back resource is HELD_BACK too (e.g. an Observation whose Patient failed,
  or the Provenance of a held-back Observation).
- The remaining resources are loaded in one transaction. If the server rejects the transaction, each
  resource is loaded on its own in dependency order, so one bad resource does not block the rest.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from doc2fhir_contracts import (
    ConversionReport,
    ConversionSummary,
    FindingsDocument,
    Issue,
    ResourceOutcome,
    ResourceOutcomeStatus,
    Severity,
    Stage,
    Tool,
    ValidationMessage,
)

from doc2fhir_fhir import __version__
from doc2fhir_fhir.client import operation_outcome_messages
from doc2fhir_fhir.mapper import MappingResult, map_findings
from doc2fhir_fhir.ports import FhirLoaderPort

BLOCKING = {"fatal", "error"}
_ORDER = {
    "Patient": 0,
    "DocumentReference": 1,
    "Encounter": 2,
    "Observation": 3,
    "Condition": 3,
    "MedicationAdministration": 3,
    "Procedure": 3,
    "Provenance": 4,
}


def convert_and_load(
    doc: FindingsDocument,
    *,
    client: FhirLoaderPort | None,
    validate: bool = True,
    load: bool = True,
    assume_timezone: str | None = None,
    converted_at: str | None = None,
    progress: Callable[[str], None] | None = None,
    emit_refuted_conditions: bool = False,
) -> tuple[ConversionReport, dict[str, Any]]:
    """Returns (report, bundle of the resources that passed). With client=None, only converts.

    `progress` receives one-line status messages (validation makes one server call per resource)."""
    say = progress or (lambda _message: None)
    say(f"converting {len(doc.findings)} findings to FHIR")
    mapping = map_findings(
        doc, assume_timezone=assume_timezone, emit_refuted_conditions=emit_refuted_conditions
    )
    say(f"{len(mapping.entries)} FHIR resources mapped")
    issues = list(mapping.issues)
    validation: dict[str, list[ValidationMessage]] = {}
    held: dict[str, str] = {}

    if client is not None and validate:
        n = len(mapping.entries)
        step = max(1, n // 10)
        say(f"validating {n} resources with the server's $validate (one call each)")
        for i, e in enumerate(mapping.entries, 1):
            msgs = client.validate(e.resource)
            validation[e.key] = msgs
            errors = [m for m in msgs if m.severity in BLOCKING]
            if errors:
                held[e.key] = f"validation_error: {errors[0].diagnostics[:200]}"
            if i % step == 0 or i == n:
                say(f"  validated {i}/{n} resources, {len(held)} with errors so far")
        _propagate_holds(mapping, held)
        if held:
            say(f"{len(held)} resources held back (validation errors, or depending on one)")

    passing = {e.key for e in mapping.entries if e.key not in held}
    bundle = mapping.bundle(passing)

    load_status: dict[str, tuple[ResourceOutcomeStatus, str | None, str | None]] = {}
    loaded = client is not None and load
    if client is not None and load and passing:
        say(f"loading {len(passing)} resources to the server in one transaction")
        load_status = _load(client, mapping, passing, issues, say)

    outcomes: list[ResourceOutcome] = []
    for e in mapping.entries:
        msgs = validation.get(e.key, [])
        status: ResourceOutcomeStatus
        reason: str | None
        location: str | None
        if e.key in held:
            status, reason, location = ResourceOutcomeStatus.HELD_BACK, held[e.key], None
        elif e.key in load_status:
            status, reason, location = load_status[e.key]
        else:
            status, reason, location = ResourceOutcomeStatus.CONVERTED, None, None
        outcomes.append(
            ResourceOutcome(
                resource_type=e.resource["resourceType"],
                local_id=e.key,
                finding_id=e.finding_id,
                status=status,
                reason=reason,
                server_location=location,
                validation=msgs,
            )
        )
    outcomes.extend(mapping.skipped)

    all_msgs = [m for msgs in validation.values() for m in msgs]
    findings_converted = len(
        {
            o.finding_id
            for o in outcomes
            if o.finding_id
            and o.status
            not in (
                ResourceOutcomeStatus.SKIPPED,
                ResourceOutcomeStatus.HELD_BACK,
                ResourceOutcomeStatus.FAILED,
            )
        }
    )
    report = ConversionReport(
        converter=Tool(name="doc2fhir-fhir", version=__version__),
        converted_at=converted_at or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        document_id=doc.source.document_id,
        server=client.base_url if client else None,
        validated=client is not None and validate,
        loaded=loaded,
        outcomes=outcomes,
        issues=issues,
        summary=ConversionSummary(
            findings_total=len(doc.findings),
            findings_converted=findings_converted,
            findings_skipped=len(mapping.skipped),
            resources_total=len(mapping.entries),
            resources_held_back=len(held),
            resources_loaded=sum(
                1
                for s, _, _ in load_status.values()
                if s in (ResourceOutcomeStatus.CREATED, ResourceOutcomeStatus.UPDATED)
            ),
            validation_errors=sum(1 for m in all_msgs if m.severity in BLOCKING),
            validation_warnings=sum(1 for m in all_msgs if m.severity == "warning"),
        ),
    )
    return report, bundle


def _propagate_holds(mapping: MappingResult, held: dict[str, str]) -> None:
    changed = True
    while changed:
        changed = False
        for e in mapping.entries:
            if e.key in held:
                continue
            bad = [d for d in e.depends_on if d in held]
            if bad:
                held[e.key] = f"depends_on_held_back:{bad[0]}"
                changed = True


def _status_from_response(status_line: str) -> ResourceOutcomeStatus:
    code = status_line.split()[0] if status_line else ""
    if code == "201":
        return ResourceOutcomeStatus.CREATED
    if code.startswith("2"):
        return ResourceOutcomeStatus.UPDATED
    return ResourceOutcomeStatus.FAILED


def _load(
    client: FhirLoaderPort,
    mapping: MappingResult,
    passing: set[str],
    issues: list[Issue],
    say: Callable[[str], None],
) -> dict[str, tuple[ResourceOutcomeStatus, str | None, str | None]]:
    out: dict[str, tuple[ResourceOutcomeStatus, str | None, str | None]] = {}
    entries = [e for e in mapping.entries if e.key in passing]
    resp = client.transaction(mapping.bundle(passing))
    if resp.status_code < 300 and resp.body and resp.body.get("resourceType") == "Bundle":
        for e, r in zip(entries, resp.body.get("entry", []), strict=False):
            rr = r.get("response", {})
            out[e.key] = (_status_from_response(str(rr.get("status", ""))), None, rr.get("location"))
        return out

    detail = _error_text(resp.body, resp.text)
    issues.append(
        Issue(
            severity=Severity.WARNING,
            stage=Stage.LOAD,
            code="transaction_rejected_loading_individually",
            message=(
                f"Server rejected the transaction (HTTP {resp.status_code}: {detail}); loading one by one."
            ),
        )
    )
    say(
        f"server rejected the transaction (HTTP {resp.status_code}); "
        f"loading {len(entries)} resources one by one"
    )
    failed: set[str] = set()
    for e in sorted(entries, key=lambda x: _ORDER.get(x.resource["resourceType"], 9)):
        bad = [d for d in e.depends_on if d in failed]
        if bad:
            failed.add(e.key)
            out[e.key] = (ResourceOutcomeStatus.HELD_BACK, f"depends_on_failed:{bad[0]}", None)
            continue
        r = client.put(e.resource)
        if r.status_code < 300:
            status = ResourceOutcomeStatus.CREATED if r.status_code == 201 else ResourceOutcomeStatus.UPDATED
            out[e.key] = (status, None, e.key)
        else:
            failed.add(e.key)
            out[e.key] = (
                ResourceOutcomeStatus.FAILED,
                f"HTTP {r.status_code}: {_error_text(r.body, r.text)}",
                None,
            )
    return out


def _error_text(body: dict[str, Any] | None, text: str) -> str:
    if body and body.get("resourceType") == "OperationOutcome":
        msgs = operation_outcome_messages(body)
        if msgs:
            return msgs[0].diagnostics[:300]
    return text[:300]
