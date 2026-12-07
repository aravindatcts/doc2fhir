"""Patient timeline: the run's FHIR bundle plus a (mocked, read-only) FHIR server. Synthetic data only."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from doc2fhir_api.app import create_app
from doc2fhir_api.fhir_source import fetch_patient_resources
from doc2fhir_api.timeline import ServerSnapshot, TimelinePatient, build_timeline, time_precision
from doc2fhir_cli.cli import RunResult, run_pdf
from doc2fhir_fhir.citations import EXT_CITATION, EXT_STATED_TIME, ID_MRN, TAG_EFFECTIVE_TIME_SOURCE
from fastapi.testclient import TestClient

BASE = "http://fhir.test/fhir"
PID = "d2f-pat-test"
LOINC = "http://loinc.org"


def _cite(page: int, quote: str, doc: str = "doc1") -> dict[str, Any]:
    return {
        "url": EXT_CITATION,
        "extension": [
            {"url": "document", "valueString": doc},
            {"url": "page", "valuePositiveInt": page},
            {"url": "charStart", "valueInteger": 10},
            {"url": "charEnd", "valueInteger": 10 + len(quote)},
            {"url": "quote", "valueString": quote},
            {"url": "channel", "valueCode": "rules"},
            {"url": "groundingStatus", "valueCode": "exact"},
            {"url": "bbox", "valueString": "0.10000,0.20000,0.30000,0.40000"},
        ],
    }


def _obs(
    oid: str, code: str, display: str, value: float, unit: str, when: str | None, **kw: Any
) -> dict[str, Any]:
    res: dict[str, Any] = {
        "resourceType": "Observation",
        "id": oid,
        "status": "final",
        "category": [{"coding": [{"code": kw.pop("category", "laboratory")}]}],
        "code": {"coding": [{"system": LOINC, "code": code, "display": display}], "text": display},
        "subject": {"reference": f"Patient/{PID}"},
        "valueQuantity": {"value": value, "unit": unit},
        "extension": [_cite(kw.pop("page", 2), f"{display} {value} {unit}", kw.pop("doc", "doc1"))],
        "meta": {"tag": [{"system": TAG_EFFECTIVE_TIME_SOURCE, "code": "note"}]},
    }
    if when:
        res["effectiveDateTime"] = when
    if "stated" in kw:
        res["extension"].append({"url": EXT_STATED_TIME, "valueString": kw.pop("stated")})
    return res


def _bundle(*resources: dict[str, Any]) -> dict[str, Any]:
    patient = {
        "resourceType": "Patient",
        "id": PID,
        "identifier": [{"system": ID_MRN, "value": "SYN-1"}],
        "name": [{"text": "Testpatient, Alex"}],
        "birthDate": "1960-01-01",
    }
    return {"resourceType": "Bundle", "entry": [{"resource": r} for r in (patient, *resources)]}


def _run_bundle() -> dict[str, Any]:
    return _bundle(
        _obs("lac2", "2524-7", "Lactate", 2.1, "mmol/L", "2026-11-10", stated="2026-11-10T06:00"),
        _obs("lac1", "2524-7", "Lactate", 4.6, "mmol/L", "2026-11-09", stated="2026-11-09T22:15"),
        _obs(
            "t1",
            "8310-5",
            "Body temperature",
            101.2,
            "F",
            "2026-11-09T21:00:00-08:00",
            category="vital-signs",
        ),
        _obs("t2", "8310-5", "Body temperature", 37.9, "C", "2026-11-10", category="vital-signs"),
        {
            "resourceType": "Condition",
            "id": "dx1",
            "code": {"coding": [{"system": "http://snomed.info/sct", "code": "91302008"}], "text": "Sepsis"},
            "verificationStatus": {"coding": [{"code": "confirmed"}]},
            "clinicalStatus": {"coding": [{"code": "active"}]},
            "extension": [_cite(1, "Sepsis")],
        },
        {"resourceType": "DocumentReference", "id": "doc"},
        {"resourceType": "Provenance", "id": "prov"},
    )


# --------------------------------------------------------------------------- building


def test_events_ordered_grouped_by_day_with_citations_and_undated() -> None:
    t = build_timeline("r1", _run_bundle(), ServerSnapshot(status="disabled"))
    assert t.patient and t.patient.mrn == "SYN-1" and t.patient.name == "Testpatient, Alex"
    assert [d.date for d in t.days] == ["2026-11-09", "2026-11-10"]
    # wall-clock order as written; the date-only temperature sorts at the start of its day
    assert [e.id for e in t.days[0].events] == ["Observation/t1", "Observation/lac1"]
    assert [e.id for e in t.days[1].events] == ["Observation/t2", "Observation/lac2"]

    lac1 = t.days[0].events[1]
    assert (lac1.time, lac1.time_precision, lac1.time_field) == (
        "2026-11-09T22:15",
        "local_datetime",
        "stated-effective-time",
    )
    assert lac1.time_source == "note" and lac1.category == "lab" and lac1.cited
    assert lac1.citations[0].page == 2 and lac1.citations[0].quote == "Lactate 4.6 mmol/L"
    assert lac1.citations[0].bboxes == [[0.1, 0.2, 0.3, 0.4]]
    assert t.days[0].events[0].time_precision == "datetime"
    assert t.days[1].events[0].time_precision == "date"

    # a Condition without any date is not placed on a guessed day
    (dx,) = t.undated
    assert dx.id == "Condition/dx1" and dx.reason == "no_time_in_source" and dx.status == "confirmed/active"
    assert t.range.start == "2026-11-09T21:00:00-08:00" and t.range.end == "2026-11-10T06:00"
    assert t.sources.run.resources == 8 and t.sources.fhir_server.status == "disabled"


def test_series_per_code_and_mixed_units_split_not_converted() -> None:
    t = build_timeline("r1", _run_bundle(), ServerSnapshot(status="disabled"))
    by = {(s.label, s.unit): [p.value for p in s.points] for s in t.series}
    assert by == {
        ("Lactate", "mmol/L"): [4.6, 2.1],
        ("Body temperature", "F"): [101.2],
        ("Body temperature", "C"): [37.9],
    }
    assert [i.code for i in t.issues] == ["mixed_units_split"]


def test_coarse_dates_and_no_patient() -> None:
    assert [
        time_precision(v) for v in ("2019", "2019-04", "2019-04-02", "2019-04-02T10:00", "2019-04-02T10:00Z")
    ] == [
        "year",
        "month",
        "date",
        "local_datetime",
        "datetime",
    ]
    hx = {"resourceType": "Condition", "id": "old", "code": {"text": "Pneumonia"}, "onsetDateTime": "2019"}
    t = build_timeline("r1", _bundle(hx), ServerSnapshot(status="disabled"))
    assert [(d.date, d.precision) for d in t.days] == [("2019", "year")]

    empty = build_timeline(
        "r2", {"resourceType": "Bundle", "entry": []}, ServerSnapshot(status="not_queried")
    )
    assert empty.patient is None and empty.days == [] and [i.code for i in empty.issues] == ["no_patient"]


def test_stated_time_that_does_not_match_its_date_is_flagged() -> None:
    bad = _obs("x", "2524-7", "Lactate", 3.0, "mmol/L", "2026-11-09", stated="2026-11-12T08:00")
    t = build_timeline("r1", _bundle(bad), ServerSnapshot(status="disabled"))
    (e,) = t.days[0].events
    assert (e.time, e.time_precision) == ("2026-11-09", "date")
    assert [i.code for i in t.issues] == ["stated_time_mismatch"]


# --------------------------------------------------------------------------- FHIR server (mocked)


class FakeServer:
    """Serves a few searches; records every request so tests can assert nothing but GET was sent."""

    def __init__(self, *, patient: bool = True, same_mrn: tuple[str, ...] = (), obs_pages: int = 1) -> None:
        self.requests: list[httpx.Request] = []
        self.patient = patient
        self.same_mrn = same_mrn
        self.obs_pages = obs_pages

    def _bundle(self, resources: list[dict[str, Any]], next_url: str | None = None) -> httpx.Response:
        body: dict[str, Any] = {
            "resourceType": "Bundle",
            "type": "searchset",
            "entry": [{"resource": r, "search": {"mode": "match"}} for r in resources],
        }
        if next_url:
            body["link"] = [{"relation": "next", "url": next_url}]
        return httpx.Response(200, json=body)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path.removeprefix("/fhir/")
        q = dict(request.url.params)
        if path == f"Patient/{PID}":
            return (
                httpx.Response(200, json={"resourceType": "Patient", "id": PID})
                if self.patient
                else (httpx.Response(404, json={"resourceType": "OperationOutcome"}))
            )
        if path.startswith("Patient/"):
            return httpx.Response(404, json={"resourceType": "OperationOutcome"})
        if path == "Patient":
            ids = (PID, *self.same_mrn) if self.patient else self.same_mrn
            return self._bundle([{"resourceType": "Patient", "id": i} for i in ids])
        if path == "Observation":
            page = int(q.get("page", "1"))
            # same id as the run, but a different value: must be flagged, not silently picked
            obs = [_obs("lac1", "2524-7", "Lactate", 9.9, "mmol/L", "2026-11-09", stated="2026-11-09T22:15")]
            if page > 1:
                # another document's reading, and a stale reading of this run's own document (doc1)
                obs = [
                    _obs(
                        f"srv{page}",
                        "2160-0",
                        "Creatinine",
                        1.0 + page,
                        "mg/dL",
                        f"2026-11-0{page}",
                        doc="doc2",
                    ),
                    _obs(f"old{page}", "59408-5", "SpO2", 9.0, "%", "2026-11-09", category="vital-signs"),
                ]
            nxt = f"{BASE}/Observation?patient={PID}&page={page + 1}" if page < self.obs_pages else None
            return self._bundle(obs, nxt)
        if path == "Encounter":
            enc = {
                "resourceType": "Encounter",
                "id": "enc1",
                "status": "finished",
                "class": {"code": "IMP", "display": "inpatient encounter"},
                "period": {"start": "2026-11-09T18:00:00Z", "end": "2026-11-12T10:00:00Z"},
            }
            return self._bundle([enc])
        return self._bundle([])


def test_server_resources_combined_flagged_and_only_read() -> None:
    fake = FakeServer(same_mrn=("other-system-pat",), obs_pages=3)
    snap = fetch_patient_resources(
        BASE,
        TimelinePatient(id=PID, mrn="SYN-1"),
        transport=httpx.MockTransport(fake),
    )
    assert snap.status == "ok" and not snap.truncated
    assert {r.method for r in fake.requests} == {"GET"}  # never writes to the shared server
    t = build_timeline("r1", _run_bundle(), snap)

    events = {e.id: e for d in t.days for e in d.events}
    assert events["Observation/lac1"].sources == ["run", "fhir_server"]
    assert events["Observation/lac1"].value == 4.6  # the run's copy is shown ...
    codes = [i.code for i in t.issues]
    assert "server_copy_differs" in codes  # ... and the difference is reported
    assert "same_mrn_other_patient_on_server" in codes

    enc = events["Encounter/enc1"]
    assert enc.sources == ["fhir_server"] and not enc.cited and enc.citations == []
    assert (enc.category, enc.label, enc.end) == (
        "encounter",
        "Encounter (inpatient encounter)",
        "2026-11-12T10:00:00Z",
    )
    # pages 2 and 3 of the Observation search were followed
    assert {"Observation/srv2", "Observation/srv3"} <= events.keys()
    # an earlier extraction of the same PDF is set aside, not placed on the timeline or in a series
    assert [e.id for e in t.superseded] == ["Observation/old2", "Observation/old3"]
    assert {e.reason for e in t.superseded} == {"same_document_not_in_this_run"}
    assert not any(e.id.startswith("Observation/old") for e in events.values())
    assert not [s for s in t.series if s.label == "SpO2"]
    assert "superseded_server_resources" in codes
    assert t.range.end == "2026-11-12T10:00:00"
    assert t.sources.fhir_server.resources == 6


def test_server_cap_truncates_and_patient_missing_and_server_down() -> None:
    fake = FakeServer(obs_pages=5)
    snap = fetch_patient_resources(
        BASE, TimelinePatient(id=PID, mrn="SYN-1"), max_per_type=2, transport=httpx.MockTransport(fake)
    )
    assert snap.truncated and "server_results_truncated" in [i.code for i in snap.issues]
    assert sum(r["resourceType"] == "Observation" for r in snap.resources) == 2

    missing = fetch_patient_resources(
        BASE,
        TimelinePatient(id=PID, mrn="SYN-1"),
        transport=httpx.MockTransport(FakeServer(patient=False, same_mrn=("x",))),
    )
    assert missing.status == "patient_not_on_server" and missing.resources == []
    assert [i.code for i in missing.issues] == ["same_mrn_other_patient_on_server"]

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    snap = fetch_patient_resources(BASE, TimelinePatient(id=PID), transport=httpx.MockTransport(down))
    assert snap.status == "unavailable" and "ConnectError" in (snap.error or "")
    t = build_timeline("r1", _run_bundle(), snap)
    assert sum(len(d.events) for d in t.days) == 4  # the bundle-only timeline still returns
    assert "fhir_server_unavailable" in [i.code for i in t.issues]


def test_next_link_to_another_server_is_not_followed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = {"resourceType": "Bundle", "link": [{"relation": "next", "url": "http://elsewhere/fhir/x"}]}
        return httpx.Response(200, json=body)

    snap = fetch_patient_resources(BASE, TimelinePatient(id=PID), transport=httpx.MockTransport(handler))
    assert snap.status == "unavailable" and "leaves" in (snap.error or "")


# --------------------------------------------------------------------------- endpoint


def _wait(client: TestClient, run_id: str) -> None:
    deadline = time.monotonic() + 10
    while client.get(f"/api/runs/{run_id}").json()["status"] == "processing":
        assert time.monotonic() < deadline
        time.sleep(0.02)


def test_timeline_endpoint(sample_pdf: Path, tmp_path: Path) -> None:
    gate = threading.Event()

    def runner(pdf_path: Path, out_dir: Path) -> RunResult:
        gate.wait(timeout=5.0)
        return run_pdf(pdf_path, out_dir=out_dir, use_llm=False, load=False)

    fake = FakeServer()
    client = TestClient(
        create_app(
            sessions_dir=tmp_path,
            runner=runner,
            fhir_base_url=BASE,
            fhir_transport=httpx.MockTransport(fake),
        )
    )
    assert client.get("/api/runs/nope/timeline").status_code == 404
    run_id = client.post(
        "/api/runs", files={"file": ("s.pdf", sample_pdf.read_bytes(), "application/pdf")}
    ).json()["run_id"]
    assert client.get(f"/api/runs/{run_id}/timeline").status_code == 409  # uploaded, not run
    client.post(f"/api/runs/{run_id}/start")
    assert client.get(f"/api/runs/{run_id}/timeline").status_code == 409  # still processing
    gate.set()
    _wait(client, run_id)

    resp = client.get(f"/api/runs/{run_id}/timeline")
    assert resp.status_code == 200
    t = resp.json()
    bundle = json.loads(next(tmp_path.glob(f"{run_id}/*.bundle.json")).read_text())
    clinical = [e for e in bundle["entry"] if e["resource"]["resourceType"] in ("Observation", "Condition")]
    placed = [e for d in t["days"] for e in d["events"] if "run" in e["sources"]]
    assert len(placed) + len(t["undated"]) == len(clinical)
    assert all(e["cited"] for e in placed)  # every run event traces back to the page (decision 0001)
    # the sample's patient is not on the fake server under this id: reported, nothing merged
    assert t["sources"]["fhir_server"]["status"] == "patient_not_on_server"
    assert {r.method for r in fake.requests} <= {"GET"}


@pytest.mark.parametrize("flag", [[], ["--no-fhir-server"]])
def test_cli_fhir_server_flags(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, flag: list[str]) -> None:
    from doc2fhir_api import cli

    seen: dict[str, Any] = {}
    monkeypatch.setattr(cli, "create_app", lambda **kw: seen.update(kw))
    monkeypatch.setattr("uvicorn.run", lambda *a, **k: None)
    cli.main(["--sessions-dir", str(tmp_path), *flag])
    assert seen["fhir_base_url"] == (None if flag else "http://localhost:8080/fhir")


def _dx(cid: str, text: str, when: str | None, page: int = 1, status: str = "confirmed") -> dict[str, Any]:
    res: dict[str, Any] = {
        "resourceType": "Condition",
        "id": cid,
        "code": {"coding": [{"system": "http://snomed.info/sct", "code": "91302008"}], "text": text},
        "verificationStatus": {"coding": [{"code": status}]},
        "extension": [_cite(page, text)],
    }
    if when:
        res["recordedDate"] = when
    return res


def test_condition_spans_run_from_first_to_last_mention() -> None:
    t = build_timeline(
        "r1",
        _bundle(
            _dx("a", "sepsis", "2026-11-09", 4),
            _dx("b", "Sepsis", "2026-11-11T08:00", 9),
            _dx("c", "sepsis", "2026-11-10T07:00", 5),
            _dx("d", "Sepsis", None, 2),  # undated: counted, does not move the span
            _dx("e", "sepsis", "2026-11-12", 7, status="refuted"),  # another status: its own span
        ),
        ServerSnapshot(status="disabled"),
    )
    confirmed, refuted = t.spans
    assert (confirmed.label, confirmed.kind, confirmed.basis) == ("Sepsis", "condition", "mentions")
    assert (confirmed.start, confirmed.end, confirmed.end_stated) == ("2026-11-09", "2026-11-11T08:00", False)
    assert confirmed.count == 4 and [m.event_id for m in confirmed.marks] == [
        "Condition/a",
        "Condition/c",
        "Condition/b",
    ]
    assert confirmed.pages == [4, 5, 9]
    assert (refuted.status, refuted.count) == ("refuted", 1)


def _ma(
    mid: str,
    when: str,
    status: str = "completed",
    *,
    dose: tuple[float, str] | None = None,
    rate: tuple[float, str] | None = None,
) -> dict[str, Any]:
    dosage: dict[str, Any] = {"text": "as written"}
    if dose:
        dosage["dose"] = {"value": dose[0], "unit": dose[1]}
    if rate:
        dosage["rateQuantity"] = {"value": rate[0], "unit": rate[1]}
    return {
        "resourceType": "MedicationAdministration",
        "id": mid,
        "status": status,
        "medicationCodeableConcept": {
            "coding": [{"system": "http://www.nlm.nih.gov/research/umls/rxnorm", "code": "7512"}],
            "text": "Norepinephrine",
        },
        "subject": {"reference": f"Patient/{PID}"},
        "effectiveDateTime": when,
        "dosage": dosage,
        "extension": [_cite(6, "Norepinephrine")],
    }


def test_medication_spans_values_and_rate_series() -> None:
    t = build_timeline(
        "r1",
        _bundle(
            _ma("m1", "2026-11-09T23:10", "in-progress", rate=(0.05, "ug/kg/min")),
            _ma("m2", "2026-11-10T02:00", "in-progress", rate=(0.12, "ug/kg/min")),
            _ma(
                "m3", "2026-11-10T09:00", "completed", dose=(4.0, "mg")
            ),  # a single dose, not part of the trend
        ),
        ServerSnapshot(status="disabled"),
    )
    events = {e.id: e for d in t.days for e in d.events}
    assert (events["MedicationAdministration/m1"].value, events["MedicationAdministration/m1"].unit) == (
        0.05,
        "ug/kg/min",
    )
    assert events["MedicationAdministration/m3"].value == 4.0
    assert events["MedicationAdministration/m1"].category == "medication"

    # one lane per drug: completed and in-progress administrations are not split
    (span,) = t.spans
    assert (span.kind, span.label, span.status, span.count) == ("medication", "Norepinephrine", None, 3)
    assert (span.start, span.end) == ("2026-11-09T23:10", "2026-11-10T09:00")

    (series,) = t.series
    assert series.unit == "ug/kg/min" and [p.value for p in series.points] == [0.05, 0.12]
