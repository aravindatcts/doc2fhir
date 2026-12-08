"""Tests for FHIR R4 clinical extraction, daily SOFA aggregation, Sepsis-3 alerts, and provenance."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from doc2fhir_fhir.citations import EXT_CITATION, EXT_STATED_TIME, ID_FINDING, ID_MRN
from doc2fhir_sofa import SofaReport, compute_sofa_from_bundle
from doc2fhir_sofa.cli import main as sofa_cli_main
from doc2fhir_sofa.fetcher import compute_sofa_from_server, validate_fhir_base_url


def _patient(pid: str = "pat-1") -> dict[str, Any]:
    return {
        "resourceType": "Patient",
        "id": pid,
        "identifier": [{"system": ID_MRN, "value": "SYN-000123"}],
        "name": [{"text": "Testpatient, Jane"}],
        "birthDate": "1960-05-01",
    }


def _obs(
    oid: str,
    loinc: str,
    value: float,
    unit: str,
    when: str,
    *,
    status: str = "final",
    page: int | None = None,
    finding_id: str | None = None,
    stated_time: str | None = None,
) -> dict[str, Any]:
    res: dict[str, Any] = {
        "resourceType": "Observation",
        "id": oid,
        "status": status,
        "code": {"coding": [{"system": "http://loinc.org", "code": loinc}]},
        "effectiveDateTime": when,
        "valueQuantity": {"value": value, "unit": unit, "code": unit},
    }
    if finding_id:
        res["identifier"] = [{"system": ID_FINDING, "value": finding_id}]
    exts: list[dict[str, Any]] = []
    if page is not None:
        exts.append(
            {
                "url": EXT_CITATION,
                "extension": [
                    {"url": "document", "valueString": "a" * 64},
                    {"url": "page", "valuePositiveInt": page},
                    {"url": "quote", "valueString": f"val {value} {unit}"},
                    {"url": "bbox", "valueString": "0.1,0.2,0.3,0.25"},
                ],
            }
        )
    if stated_time:
        exts.append({"url": EXT_STATED_TIME, "valueString": stated_time})
    if exts:
        res["extension"] = exts
    return res


def _med(
    mid: str, rxnorm: str, display: str, rate: float, unit: str, when: str, *, status: str = "in-progress"
) -> dict[str, Any]:
    return {
        "resourceType": "MedicationAdministration",
        "id": mid,
        "status": status,
        "medicationCodeableConcept": {
            "text": display,
            "coding": [{"system": "http://www.nlm.nih.gov/research/umls/rxnorm", "code": rxnorm}],
        },
        "effectiveDateTime": when,
        "dosage": {"rateQuantity": {"value": rate, "unit": unit, "code": unit}},
    }


def _proc(pid: str, snomed: str, display: str, when: str, *, status: str = "completed") -> dict[str, Any]:
    return {
        "resourceType": "Procedure",
        "id": pid,
        "status": status,
        "code": {
            "text": display,
            "coding": [{"system": "http://snomed.info/sct", "code": snomed}],
        },
        "performedDateTime": when,
    }


def _bundle(*resources: dict[str, Any]) -> dict[str, Any]:
    return {"resourceType": "Bundle", "type": "collection", "entry": [{"resource": r} for r in resources]}


def test_multiday_sepsis_progression_all_6_organs_and_sepsis3_alert() -> None:
    """Hand-calculated 3-day sepsis progression under SOFA-1 (Vincent 1996 / Sepsis-3).

    Day 1 (2026-11-09): baseline total = 4
      - Resp: PaO2 90 / FiO2 0.30 = 300 -> 1
      - Coag: Plt 160 -> 0
      - Liver: Bili 1.0 -> 0
      - CV: MAP 65 (no vaso) -> 1
      - CNS: GCS 14 -> 1
      - Renal: Cr 1.4 -> 1
    Day 2 (2026-11-10): worsening septic shock, total = 15 (delta = +11 -> Sepsis-3 alert!)
      - Resp: PaO2 70 / FiO2 0.80 = 87.5 + mechanical ventilation -> 4
      - Coag: Plt 45 -> 3
      - Liver: Bili 2.4 -> 2
      - CV: Norepinephrine 0.15 mcg/kg/min -> 4
      - CNS: GCS 11 -> 2
      - Renal: Cr 1.1 (0) vs Urine Output 400 mL/day (3) -> 3 (higher wins!)  => total = 4+3+2+4+2+3 = 18
    Day 3 (2026-11-11): improving, total = 5 (delta = +1 -> no alert under first_day, alert under zero)
      - Resp: PaO2/FiO2 direct 350 -> 1
      - Coag: Plt 110 -> 1
      - Liver: Bili 1.5 -> 1
      - CV: MAP 74 (SBP 104 / DBP 59 derived -> 74.0) -> 0
      - CNS: GCS 15 -> 0
      - Renal: Cr 2.1 -> 2
    """
    b = _bundle(
        _patient(),
        # Day 1
        _obs("pao2-1", "2703-7", 90.0, "mm[Hg]", "2026-11-09T08:00:00Z", page=1, finding_id="f-pao2-1"),
        _obs("fio2-1", "3150-0", 30.0, "%", "2026-11-09T08:20:00Z"),
        _obs("plt-1", "777-3", 160.0, "10*3/uL", "2026-11-09T09:00:00Z"),
        _obs("bili-1", "1975-2", 1.0, "mg/dL", "2026-11-09T09:00:00Z"),
        _obs("map-1", "8478-0", 65.0, "mm[Hg]", "2026-11-09T10:00:00Z"),
        _obs("gcs-1", "9269-2", 14.0, "{score}", "2026-11-09T10:00:00Z"),
        _obs("cr-1", "2160-0", 1.4, "mg/dL", "2026-11-09T09:00:00Z"),
        # Day 2 (multiple Plt readings -> worst 45 wins; entered-in-error 5 ignored)
        _obs("pao2-2", "2703-7", 70.0, "mm[Hg]", "2026-11-10T06:00:00Z"),
        _obs("fio2-2", "3150-0", 0.80, "1", "2026-11-10T06:10:00Z"),
        _proc("vent-2", "40617009", "Mechanical ventilation", "2026-11-10T05:30:00Z"),
        _obs("plt-2a", "777-3", 95.0, "10*3/uL", "2026-11-10T06:00:00Z"),
        _obs("plt-2b", "777-3", 45.0, "10*3/uL", "2026-11-10T18:00:00Z"),
        _obs("plt-err", "777-3", 5.0, "10*3/uL", "2026-11-10T19:00:00Z", status="entered-in-error"),
        _obs("bili-2", "1975-2", 2.4, "mg/dL", "2026-11-10T06:00:00Z"),
        _med("ne-2", "7512", "Norepinephrine", 0.15, "mcg/kg/min", "2026-11-10T12:00:00Z"),
        _obs("gcs-2", "9269-2", 11.0, "{score}", "2026-11-10T12:00:00Z"),
        _obs("cr-2", "2160-0", 1.1, "mg/dL", "2026-11-10T06:00:00Z"),
        _obs("uo-2", "9192-6", 400.0, "mL/d", "2026-11-10T23:00:00Z"),
        # Day 3 (MAP derived from SBP/DBP)
        _obs("pf-3", "50984-4", 350.0, "mm[Hg]", "2026-11-11T08:00:00Z"),
        _obs("plt-3", "777-3", 110.0, "10*3/uL", "2026-11-11T08:00:00Z"),
        _obs("bili-3", "1975-2", 1.5, "mg/dL", "2026-11-11T08:00:00Z"),
        _obs("sbp-3", "8480-6", 104.0, "mm[Hg]", "2026-11-11T08:00:00Z"),
        _obs("dbp-3", "8462-4", 59.0, "mm[Hg]", "2026-11-11T08:00:00Z"),
        _obs("gcs-3", "9269-2", 15.0, "{score}", "2026-11-11T08:00:00Z"),
        _obs("cr-3", "2160-0", 2.1, "mg/dL", "2026-11-11T08:00:00Z"),
    )

    rep = compute_sofa_from_bundle(b, guideline="sofa-1996-sepsis3", baseline_mode="first_day")
    assert rep.patient is not None and rep.patient.mrn == "SYN-000123"
    assert [d.date for d in rep.days] == ["2026-11-09", "2026-11-10", "2026-11-11"]
    assert [d.total_score for d in rep.days] == [4, 18, 5]
    assert [d.measured_domains for d in rep.days] == [6, 6, 6]
    assert [d.partial_data for d in rep.days] == [False, False, False]
    assert [d.delta_from_baseline for d in rep.days] == [0, 14, 1]
    assert [d.sepsis3_alert for d in rep.days] == [False, True, False]
    assert rep.max_total_score == 18 and rep.any_sepsis3_alert is True

    # Provenance & citations carried into OrganScore.evidence
    d1_resp = rep.days[0].organs["respiration"]
    assert d1_resp.score == 1 and d1_resp.evidence[0].finding_id == "f-pao2-1"
    assert d1_resp.evidence[0].citations[0].page == 1
    assert any(i.code == "excluded_observation_status" for i in rep.issues)
    assert any(i.code == "map_derived_from_bp" for i in rep.issues)

    # Zero baseline marks all days >= 2 as Sepsis-3 alerts
    rep_zero = compute_sofa_from_bundle(b, guideline="sofa-1996-sepsis3", baseline_mode="zero")
    assert rep_zero.baseline_score == 0
    assert [d.sepsis3_alert for d in rep_zero.days] == [True, True, True]


def test_missing_organs_and_flag_never_guess_rules() -> None:
    """Unmeasured organs are disclosed via min/max totals; mcg/min without weight is never guessed."""
    b = _bundle(
        _patient(),
        _obs("plt-1", "777-3", 90.0, "10*3/uL", "2026-11-09T09:00:00Z"),
        _obs("spo2-1", "59408-5", 92.0, "%", "2026-11-09T09:00:00Z"),
        _med("ne-no-wt", "7512", "Norepinephrine", 12.0, "mcg/min", "2026-11-09T10:00:00Z"),
    )
    rep = compute_sofa_from_bundle(b, guideline="sofa-1996-sepsis3")
    (day,) = rep.days
    assert day.total_score == 2
    assert day.measured_domains == 1
    assert day.min_possible_total == 2
    assert day.max_possible_total == 2 + 4 * 5
    assert day.partial_data is True
    assert day.organs["cardiovascular"].status == "insufficient_data"
    assert any(i.code == "vasopressor_dose_not_weight_based" for i in rep.issues)

    # Adding body weight (80 kg) normalizes 12 mcg/min -> 0.15 mcg/kg/min (SOFA-1 CV = 4)
    b_wt = _bundle(
        _patient(),
        _obs("wt", "29463-7", 80.0, "kg", "2026-11-09T07:00:00Z"),
        _obs("plt-1", "777-3", 90.0, "10*3/uL", "2026-11-09T09:00:00Z"),
        _obs("spo2-1", "59408-5", 92.0, "%", "2026-11-09T09:00:00Z"),
        _med("ne-wt", "7512", "Norepinephrine", 12.0, "mcg/min", "2026-11-09T10:00:00Z"),
    )
    rep_wt = compute_sofa_from_bundle(b_wt, guideline="sofa-2-2025", assume_room_air_fio2=True)
    (day_wt,) = rep_wt.days
    # SpO2 92 / 0.21 = 438.1 -> SOFA-2 Resp = 0; Plt 90 -> SOFA-2 Hemostasis = 2; NE 0.15 -> SOFA-2 CV = 2
    assert day_wt.organs["respiration"].score == 0
    assert day_wt.organs["coagulation"].score == 2
    assert day_wt.organs["cardiovascular"].score == 2
    assert day_wt.total_score == 4 and day_wt.measured_domains == 3
    assert any(i.code == "vasopressor_weight_normalized" for i in rep_wt.issues)
    assert any(i.code == "fio2_assumed_room_air" for i in rep_wt.issues)


def test_fetcher_is_strictly_read_only_get_and_computes_report() -> None:
    seen_requests: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append((request.method, str(request.url)))
        assert request.method == "GET", f"Non-GET request issued: {request.method}"
        path = request.url.path
        if path.endswith("/Patient/pat-1"):
            return httpx.Response(200, json=_patient("pat-1"))
        if path.endswith("/Observation"):
            return httpx.Response(
                200,
                json={
                    "resourceType": "Bundle",
                    "type": "searchset",
                    "entry": [
                        {
                            "search": {"mode": "match"},
                            "resource": _obs("plt-1", "777-3", 95.0, "10*3/uL", "2026-11-09T08:00:00Z"),
                        },
                        {
                            "search": {"mode": "match"},
                            "resource": _obs("cr-1", "2160-0", 2.4, "mg/dL", "2026-11-09T08:00:00Z"),
                        },
                    ],
                },
            )
        if path.endswith("/MedicationAdministration") or path.endswith("/Procedure"):
            return httpx.Response(200, json={"resourceType": "Bundle", "type": "searchset", "entry": []})
        return httpx.Response(404, json={"resourceType": "OperationOutcome"})

    transport = httpx.MockTransport(handler)
    report = compute_sofa_from_server(
        "http://fhir.test/fhir",
        "pat-1",
        guideline="sofa-1996-sepsis3",
        transport=transport,
    )
    assert len(seen_requests) == 4
    assert all(method == "GET" for method, _ in seen_requests)
    assert report.source_mode == "server"
    assert report.fhir_server.status == "ok"
    assert report.fhir_server.resources == 3
    assert report.patient is not None and report.patient.mrn == "SYN-000123"
    assert len(report.days) == 1
    assert report.days[0].organs["coagulation"].score == 2
    assert report.days[0].organs["renal"].score == 2
    assert report.days[0].total_score == 4


def test_fetcher_handles_patient_not_on_server_and_unavailable() -> None:
    not_found_transport = httpx.MockTransport(
        lambda req: httpx.Response(404, json={"resourceType": "OperationOutcome"})
    )
    rep_missing = compute_sofa_from_server(
        "http://fhir.test/fhir", "missing-pat", transport=not_found_transport
    )
    assert rep_missing.fhir_server.status == "patient_not_on_server"
    assert rep_missing.days == []
    assert any(i.code == "patient_not_on_server" for i in rep_missing.issues)

    def fail_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    rep_down = compute_sofa_from_server(
        "http://fhir.test/fhir", "pat-1", transport=httpx.MockTransport(fail_handler)
    )
    assert rep_down.fhir_server.status == "unavailable"
    assert rep_down.fhir_server.error is not None
    assert rep_down.days == []
    assert any(i.code == "fhir_server_unavailable" for i in rep_down.issues)


def test_validate_fhir_base_url_rejects_non_http() -> None:
    with pytest.raises(ValueError):
        validate_fhir_base_url("file:///etc/passwd")
    with pytest.raises(ValueError):
        validate_fhir_base_url("ftp://fhir.example/fhir")
    assert validate_fhir_base_url("http://localhost:8080/fhir/") == "http://localhost:8080/fhir"


def test_cli_bundle_summary_and_json_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bundle = _bundle(
        _patient("pat-cli"),
        _obs("plt-d1", "777-3", 180.0, "10*3/uL", "2026-11-08T08:00:00Z"),
        _obs("cr-d1", "2160-0", 0.9, "mg/dL", "2026-11-08T08:00:00Z"),
        _obs("plt-d2", "777-3", 75.0, "10*3/uL", "2026-11-09T08:00:00Z"),
        _obs("cr-d2", "2160-0", 2.5, "mg/dL", "2026-11-09T08:00:00Z"),
    )
    bundle_path = tmp_path / "patient.bundle.json"
    out_path = tmp_path / "sofa.json"
    bundle_path.write_text(json.dumps(bundle), encoding="utf-8")

    rc = sofa_cli_main(["--bundle", str(bundle_path), "--output", str(out_path)])
    assert rc == 0
    captured = capsys.readouterr().out
    assert "SOFA Report (sofa-1996-sepsis3)" in captured
    assert "SEPSIS-3 (>=2)" in captured
    assert out_path.exists()
    parsed = SofaReport.model_validate_json(out_path.read_text(encoding="utf-8"))
    assert len(parsed.days) == 2
    assert parsed.days[1].sepsis3_alert is True

    rc_json = sofa_cli_main(["--bundle", str(bundle_path), "--json", "--guideline", "sofa-2-2025"])
    assert rc_json == 0
    parsed_stdout = SofaReport.model_validate_json(capsys.readouterr().out)
    assert parsed_stdout.guideline == "sofa-2-2025"

    rc_missing = sofa_cli_main(["--bundle", str(tmp_path / "does-not-exist.json")])
    assert rc_missing == 1
