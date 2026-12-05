"""Loader behaviour with a fake server: hold-back, dependency propagation, fallback loading, report."""

from __future__ import annotations

from typing import Any

from doc2fhir_contracts import FindingsDocument, ResourceOutcomeStatus, ValidationMessage
from doc2fhir_fhir.client import ServerResponse
from doc2fhir_fhir.loader import convert_and_load


class FakeServer:
    def __init__(
        self,
        *,
        invalid: set[str] | None = None,
        warn: set[str] | None = None,
        reject_transaction: bool = False,
        reject_put: set[str] | None = None,
    ) -> None:
        self.base_url = "http://fake/fhir"
        self.invalid = invalid or set()
        self.warn = warn or set()
        self.reject_transaction = reject_transaction
        self.reject_put = reject_put or set()
        self.stored: dict[str, dict[str, Any]] = {}
        self.transactions = 0

    def validate(self, resource: dict[str, Any]) -> list[ValidationMessage]:
        rt = resource["resourceType"]
        out = []
        if rt in self.invalid:
            out.append(ValidationMessage(severity="error", code="invalid", diagnostics=f"bad {rt}"))
        if rt in self.warn:
            out.append(ValidationMessage(severity="warning", code="informational", diagnostics=f"warn {rt}"))
        return out

    def transaction(self, bundle: dict[str, Any]) -> ServerResponse:
        self.transactions += 1
        if self.reject_transaction:
            return ServerResponse(
                400,
                {
                    "resourceType": "OperationOutcome",
                    "issue": [{"severity": "error", "code": "processing", "diagnostics": "boom"}],
                },
                "",
            )
        entries = []
        for e in bundle["entry"]:
            key = e["request"]["url"]
            status = "200 OK" if key in self.stored else "201 Created"
            self.stored[key] = e["resource"]
            entries.append({"response": {"status": status, "location": f"{key}/_history/1"}})
        return ServerResponse(200, {"resourceType": "Bundle", "entry": entries}, "")

    def put(self, resource: dict[str, Any]) -> ServerResponse:
        key = f"{resource['resourceType']}/{resource['id']}"
        if resource["resourceType"] in self.reject_put:
            return ServerResponse(422, None, "nope")
        code = 200 if key in self.stored else 201
        self.stored[key] = resource
        return ServerResponse(code, {"resourceType": resource["resourceType"]}, "")


def _statuses(report: Any) -> dict[str, set[ResourceOutcomeStatus]]:
    out: dict[str, set[ResourceOutcomeStatus]] = {}
    for o in report.outcomes:
        out.setdefault(o.resource_type, set()).add(o.status)
    return out


def test_happy_path_loads_everything_and_reload_is_idempotent(findings_doc: FindingsDocument) -> None:
    srv = FakeServer(warn={"Observation"})
    report, bundle = convert_and_load(findings_doc, client=srv)  # type: ignore[arg-type]
    s = report.summary
    assert s.resources_held_back == 0
    assert s.resources_loaded == s.resources_total == len(bundle["entry"])
    assert s.validation_warnings > 0  # warnings are kept, not dropped
    assert all(
        o.status is ResourceOutcomeStatus.CREATED
        for o in report.outcomes
        if o.local_id.count("/") == 1 and o.status is not ResourceOutcomeStatus.SKIPPED
    )

    report2, _ = convert_and_load(findings_doc, client=srv)  # type: ignore[arg-type]
    loaded2 = [o for o in report2.outcomes if o.status is not ResourceOutcomeStatus.SKIPPED]
    assert loaded2 and all(o.status is ResourceOutcomeStatus.UPDATED for o in loaded2)
    assert len(srv.stored) == s.resources_total  # no duplicates


def test_invalid_observations_are_held_back_with_their_provenance(findings_doc: FindingsDocument) -> None:
    srv = FakeServer(invalid={"Observation"})
    report, bundle = convert_and_load(findings_doc, client=srv)  # type: ignore[arg-type]
    st = _statuses(report)
    assert st["Observation"] == {ResourceOutcomeStatus.HELD_BACK, ResourceOutcomeStatus.SKIPPED}
    assert ResourceOutcomeStatus.CREATED in st["Condition"]  # the rest still loads
    held_prov = [
        o
        for o in report.outcomes
        if o.resource_type == "Provenance" and o.status is ResourceOutcomeStatus.HELD_BACK
    ]
    held_obs = [
        o
        for o in report.outcomes
        if o.resource_type == "Observation" and o.status is ResourceOutcomeStatus.HELD_BACK
    ]
    assert len(held_prov) == len(held_obs)
    assert all(o.reason and o.reason.startswith("depends_on_held_back:Observation/") for o in held_prov)
    assert all(e["resource"]["resourceType"] != "Observation" for e in bundle["entry"])


def test_invalid_patient_holds_back_everything(findings_doc: FindingsDocument) -> None:
    srv = FakeServer(invalid={"Patient"})
    report, bundle = convert_and_load(findings_doc, client=srv)  # type: ignore[arg-type]
    assert report.summary.resources_held_back == report.summary.resources_total
    assert bundle["entry"] == []
    assert srv.transactions == 0


def test_rejected_transaction_falls_back_to_one_by_one(findings_doc: FindingsDocument) -> None:
    srv = FakeServer(reject_transaction=True, reject_put={"Condition"})
    report, _ = convert_and_load(findings_doc, client=srv)  # type: ignore[arg-type]
    st = _statuses(report)
    assert ResourceOutcomeStatus.CREATED in st["Observation"]
    assert ResourceOutcomeStatus.FAILED in st["Condition"]
    cond_prov = [
        o
        for o in report.outcomes
        if o.resource_type == "Provenance" and o.status is ResourceOutcomeStatus.HELD_BACK
    ]
    assert cond_prov and all("depends_on_failed:Condition/" in (o.reason or "") for o in cond_prov)
    assert any(i.code == "transaction_rejected_loading_individually" for i in report.issues)


def test_convert_only_without_server(findings_doc: FindingsDocument) -> None:
    report, bundle = convert_and_load(findings_doc, client=None)
    assert not report.validated and not report.loaded
    assert {o.status for o in report.outcomes} == {
        ResourceOutcomeStatus.CONVERTED,
        ResourceOutcomeStatus.SKIPPED,
    }
    assert len(bundle["entry"]) == report.summary.resources_total
