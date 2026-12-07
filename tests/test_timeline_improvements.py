"""Timeline improvements: printed lab flags and ranges, the review list, unit conversion in trends, the cached
parallel server read, and one timeline across a patient's runs. Synthetic data only."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
from doc2fhir_api.app import create_app
from doc2fhir_api.fhir_source import ServerCache
from doc2fhir_api.timeline import RunInput, ServerSnapshot, TimelinePatient, build_timeline, merge_runs
from doc2fhir_cli.cli import RunResult
from doc2fhir_contracts import FindingsDocument
from doc2fhir_extract import rules
from doc2fhir_extract.pdf import PageText
from doc2fhir_fhir.mapper import map_findings
from fastapi.testclient import TestClient

from tests.test_timeline import BASE, PID, FakeServer, _bundle, _obs, _wait

DOC = "f" * 64
LABS = """LABORATORY RESULTS - 2026-11-09
Collected: 2026-11-09 05:55 Received: 06:01 Resulted: 06:12
Lactate 4.6 mmol/L H Ref 0.5-2.2
Potassium 4.8 mmol/L Ref 3.5-5.1
Sodium 133 mmol/L L
Lactate 3.1 mmol/L H then repeat
"""


def _page(text: str) -> PageText:
    return PageText(page_number=1, width_pt=612.0, height_pt=792.0, rotation=0, text=text)


# --------------------------------------------------------------------------- 3. printed flags and ranges


def test_printed_flag_and_reference_range_are_read_and_mapped(findings_doc: FindingsDocument) -> None:
    found, _ = rules.extract_page(document_id=DOC, page=_page(LABS), ctx=rules.PageContext())
    got = [(f.label, f.attributes.get("interpretation"), f.attributes.get("reference_range")) for f in found]
    assert got == [
        ("Lactate", "H", "0.5-2.2"),
        ("Potassium", None, "3.5-5.1"),
        ("Sodium", "L", None),
        ("Lactate", None, None),  # "H then repeat": a letter in a sentence is not a printed flag
    ]
    lactate = found[0]
    s, e = (int(x) for x in lactate.attributes["reference_range_chars"].split("-"))
    assert LABS[s:e] == "Ref 0.5-2.2"  # traceable to the page

    result = map_findings(findings_doc.model_copy(update={"findings": found}))
    obs = {e.finding_id: e.resource for e in result.entries if e.resource["resourceType"] == "Observation"}
    lac = obs[lactate.finding_id]
    assert lac["interpretation"][0]["coding"][0]["code"] == "H"
    assert lac["referenceRange"][0]["low"] == {
        "value": 0.5,
        "unit": "mmol/L",
        "system": "http://unitsofmeasure.org",
        "code": "mmol/L",
    }
    assert (
        "interpretation" not in obs[found[1].finding_id] and "referenceRange" not in obs[found[2].finding_id]
    )


def _flagged(
    oid: str, value: float, when: str, flag: str | None, rng: tuple[float, float] | None
) -> dict[str, Any]:
    res = _obs(oid, "2524-7", "Lactate", value, "mmol/L", when)
    if flag:
        res["interpretation"] = [{"coding": [{"code": flag}], "text": flag}]
    if rng:
        res["referenceRange"] = [
            {"low": {"value": rng[0], "unit": "mmol/L"}, "high": {"value": rng[1], "unit": "mmol/L"}}
        ]
    return res


def test_flags_say_whether_printed_or_computed_from_the_printed_range() -> None:
    t = build_timeline(
        "r1",
        _bundle(
            _flagged("a", 4.6, "2026-11-09T05:55", "H", (0.5, 2.2)),
            _flagged("b", 3.0, "2026-11-10", None, None),  # a value quoted in a note: no flag printed
            _flagged("c", 1.1, "2026-11-11", None, (0.5, 2.2)),
        ),
        ServerSnapshot(status="disabled"),
    )
    (series,) = t.series
    assert series.reference_range is not None and (
        series.reference_range.low,
        series.reference_range.high,
    ) == (
        0.5,
        2.2,
    )
    assert [(p.flag, p.flag_basis) for p in series.points] == [
        ("high", "printed"),
        ("high", "range"),
        (None, None),
    ]
    events = {e.id: e for d in t.days for e in d.events}
    assert (events["Observation/a"].interpretation, events["Observation/b"].flag_basis) == ("H", "range")


def test_differing_printed_ranges_draw_no_band() -> None:
    t = build_timeline(
        "r1",
        _bundle(
            _flagged("a", 4.6, "2026-11-09", "H", (0.5, 2.2)),
            _flagged("b", 1.9, "2026-11-10", None, (0.5, 1.9)),
        ),
        ServerSnapshot(status="disabled"),
    )
    assert t.series[0].reference_range is None
    assert "reference_ranges_differ" in {i.code for i in t.issues}
    assert [p.flag_basis for p in t.series[0].points] == ["printed", None]


# --------------------------------------------------------------------------- 4. review list


def test_findings_kept_for_review_are_listed_apart_with_their_reason() -> None:
    findings = {
        "findings": [
            {
                "finding_id": "r1",
                "kind": "vital",
                "label": "MAP",
                "value_text": "68-74",
                "status": "needs_review",
                "status_reason": "value_range_not_extracted",
                "effective_time": "2026-11-10T11:00:00",
                "citations": [
                    {
                        "document_id": "doc1",
                        "page": 12,
                        "char_start": 1,
                        "char_end": 10,
                        "quote": "MAP 68-74",
                        "channel": "rules",
                        "grounding_status": "exact",
                        "bboxes": [{"x0": 0.1, "y0": 0.2, "x1": 0.3, "y1": 0.4}],
                    }
                ],
            },
            {"finding_id": "r2", "kind": "medication", "label": "Lisinopril", "status": "needs_review"},
            {"finding_id": "ok", "kind": "lab", "label": "Lactate", "status": "accepted"},
        ]
    }
    t = build_timeline("r1", _bundle(), ServerSnapshot(status="disabled"), findings)
    assert [(r.id, r.category, r.reason, r.time) for r in t.review] == [
        ("Finding/r1", "vital", "value_range_not_extracted", "2026-11-10T11:00:00"),
        ("Finding/r2", "medication", "needs_review", None),
    ]
    assert t.review[0].citations[0].bboxes == [[0.1, 0.2, 0.3, 0.4]] and t.review[0].finding_id == "r1"
    assert not t.days  # never placed among the FHIR events
    (lane,) = [s for s in t.spans if s.kind == "review"]
    assert (lane.basis, lane.count, [m.event_id for m in lane.marks]) == ("marks", 1, ["Finding/r1"])


# --------------------------------------------------------------------------- 5. unit conversion


def _temp(oid: str, value: float, unit: str, code: str, when: str) -> dict[str, Any]:
    res = _obs(oid, "8310-5", "Body temperature", value, unit, when, category="vital-signs")
    res["valueQuantity"]["code"] = code
    return res


def test_exact_unit_conversions_keep_one_trend_and_the_value_as_written() -> None:
    t = build_timeline(
        "r1",
        _bundle(
            _temp("t1", 38.4, "C", "Cel", "2026-11-09T06:00"),
            _temp("t2", 102.2, "F", "[degF]", "2026-11-09T08:00"),
            _temp("t3", 37.5, "C", "Cel", "2026-11-10T08:00"),
        ),
        ServerSnapshot(status="disabled"),
    )
    (series,) = t.series
    assert (series.unit, series.converted_from) == ("C", ["F"])
    assert [(p.value, p.original_value, p.original_unit) for p in series.points] == [
        (38.4, None, None),
        (39.0, 102.2, "F"),
        (37.5, None, None),
    ]
    events = {e.id: e for d in t.days for e in d.events}
    assert (events["Observation/t2"].value, events["Observation/t2"].unit) == (102.2, "F")  # as written
    assert "units_converted" in {i.code for i in t.issues}


def test_analyte_dependent_units_are_never_converted() -> None:
    glucose = [
        _obs("g1", "2345-7", "Glucose", 212, "mg/dL", "2026-11-09"),
        _obs("g2", "2345-7", "Glucose", 11.8, "mmol/L", "2026-11-10"),
    ]
    t = build_timeline("r1", _bundle(*glucose), ServerSnapshot(status="disabled"))
    assert sorted(s.unit or "" for s in t.series) == ["mg/dL", "mmol/L"]
    assert "mixed_units_split" in {i.code for i in t.issues}


# --------------------------------------------------------------------------- 6. cached, parallel server read


def test_server_read_is_cached_and_refresh_reads_again() -> None:
    fake = FakeServer()
    transport = httpx.MockTransport(fake)
    cache = ServerCache(ttl_s=60)
    patient = TimelinePatient(id=PID, mrn="SYN-1")
    first = cache.get_or_fetch(BASE, patient, transport=transport)
    n = len(fake.requests)
    second = cache.get_or_fetch(BASE, patient, transport=transport)
    assert (first.cached, second.cached, len(fake.requests)) == (False, True, n)
    assert [r.get("id") for r in second.resources] == [r.get("id") for r in first.resources]
    third = cache.get_or_fetch(BASE, patient, refresh=True, transport=transport)
    assert not third.cached and len(fake.requests) == 2 * n
    assert third.fetched_at is not None
    assert {r.method for r in fake.requests} == {"GET"}


def test_failed_reads_are_not_cached() -> None:
    def down(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    cache = ServerCache(ttl_s=60)
    patient = TimelinePatient(id=PID)
    assert cache.get_or_fetch(BASE, patient, transport=httpx.MockTransport(down)).status == "unavailable"
    fake = FakeServer()
    assert cache.get_or_fetch(BASE, patient, transport=httpx.MockTransport(fake)).status == "ok"


# --------------------------------------------------------------------------- 7. several runs of one patient


def _run_bundle(doc: str, *obs: dict[str, Any]) -> dict[str, Any]:
    b = _bundle(*obs)
    b["entry"].append(
        {
            "resource": {
                "resourceType": "DocumentReference",
                "id": f"d2f-doc-{doc}",
                "identifier": [
                    {"system": "https://doc2fhir.local/fhir/identifier/document-sha256", "value": doc}
                ],
            }
        }
    )
    return b


def test_each_document_counts_once_using_its_latest_run() -> None:
    old = RunInput(
        "run-a",
        "2026-12-01T00:00:00Z",
        _run_bundle("doc1", _obs("x1", "2524-7", "Lactate", 9.9, "mmol/L", "2026-11-09")),
    )
    new = RunInput(
        "run-b",
        "2026-12-02T00:00:00Z",
        _run_bundle("doc1", _obs("x2", "2524-7", "Lactate", 4.2, "mmol/L", "2026-11-09")),
    )
    other = RunInput(
        "run-c",
        "2026-12-03T00:00:00Z",
        _run_bundle("doc2", _obs("x3", "2524-7", "Lactate", 1.1, "mmol/L", "2026-11-12")),
    )
    bundle, _, refs, issues = merge_runs([new, other, old])
    ids = {e["resource"]["id"] for e in bundle["entry"]}
    assert {"x2", "x3"} <= ids and "x1" not in ids
    assert [r.run_id for r in refs] == ["run-b", "run-c"]
    assert [i.code for i in issues] == ["earlier_run_of_same_document_skipped"]


def test_patient_timeline_endpoint_combines_runs(tmp_path: Path) -> None:
    payloads = iter(
        [
            _run_bundle("doc1", _obs("y1", "2524-7", "Lactate", 4.6, "mmol/L", "2026-11-09")),
            _run_bundle("doc2", _obs("y2", "2524-7", "Lactate", 1.2, "mmol/L", "2026-11-12")),
        ]
    )

    def runner(pdf_path: Path, out_dir: Path) -> RunResult:
        stem = out_dir / pdf_path.stem
        bundle_path, findings_path, report_path = (
            stem.with_suffix(".bundle.json"),
            stem.with_suffix(".findings.json"),
            stem.with_suffix(".report.json"),
        )
        bundle_path.write_text(json.dumps(next(payloads)))
        findings_path.write_text(json.dumps({"findings": [], "source": {"page_count": 1}}))
        report_path.write_text("{}")
        return RunResult(findings_path=findings_path, bundle_path=bundle_path, report_path=report_path)

    client = TestClient(create_app(sessions_dir=tmp_path, runner=runner))
    for name in ("a.pdf", "b.pdf"):
        rid = client.post("/api/runs", files={"file": (name, b"%PDF-1.4", "application/pdf")}).json()[
            "run_id"
        ]
        client.post(f"/api/runs/{rid}/start")
        _wait(client, rid)
    t = client.get(f"/api/patients/{PID}/timeline").json()
    assert t["run_id"] == f"patient:{PID}"
    assert sorted(r["filename"] for r in t["runs"]) == ["a.pdf", "b.pdf"]
    assert [p["value"] for p in t["series"][0]["points"]] == [4.6, 1.2]
    assert client.get("/api/patients/nobody/timeline").status_code == 404
