"""Integration tests for FastAPI SOFA endpoints (`/api/runs/.../sofa` and `/api/patients/.../sofa`)."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from doc2fhir_api.app import create_app
from doc2fhir_cli.cli import RunResult
from doc2fhir_fhir.citations import ID_MRN
from doc2fhir_sofa import SofaReport
from fastapi.testclient import TestClient


def _wait_completed(client: TestClient, run_id: str, timeout_s: float = 5.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        resp = client.get(f"/api/runs/{run_id}")
        assert resp.status_code == 200
        status = resp.json()["status"]
        if status == "completed":
            return
        if status == "failed":
            raise AssertionError(f"Run failed: {resp.json()}")
        time.sleep(0.02)
    raise AssertionError(f"Run {run_id} did not complete in time")


def _patient_res(pid: str = "pat-sofa-1") -> dict[str, Any]:
    return {
        "resourceType": "Patient",
        "id": pid,
        "identifier": [{"system": ID_MRN, "value": "SYN-SOFA-1"}],
        "name": [{"text": "Sofa, Synthetic"}],
        "birthDate": "1955-03-10",
    }


def _obs_res(oid: str, loinc: str, value: float, unit: str, when: str) -> dict[str, Any]:
    return {
        "resourceType": "Observation",
        "id": oid,
        "status": "final",
        "code": {"coding": [{"system": "http://loinc.org", "code": loinc}]},
        "effectiveDateTime": when,
        "valueQuantity": {"value": value, "unit": unit, "code": unit},
    }


def _make_runner(bundle: dict[str, Any]) -> Callable[[Path, Path], RunResult]:
    def _runner(pdf_path: Path, out_dir: Path) -> RunResult:
        out_dir.mkdir(parents=True, exist_ok=True)
        findings_path = out_dir / "sample.findings.json"
        bundle_path = out_dir / "sample.bundle.json"
        report_path = out_dir / "sample.conversion-report.json"
        findings_path.write_text(
            json.dumps(
                {
                    "schema_version": "0.1.0",
                    "source": {"document_id": "a" * 64, "filename": pdf_path.name, "page_count": 1},
                    "findings": [],
                }
            ),
            encoding="utf-8",
        )
        bundle_path.write_text(json.dumps(bundle), encoding="utf-8")
        report_path.write_text(json.dumps({"counts": {}}), encoding="utf-8")
        return RunResult(
            findings_path=findings_path,
            bundle_path=bundle_path,
            report_path=report_path,
        )

    return _runner


def _mock_fhir_transport(patient_id: str, server_obs: list[dict[str, Any]]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        path = request.url.path
        if path.endswith(f"/Patient/{patient_id}"):
            return httpx.Response(200, json=_patient_res(patient_id))
        if path.endswith("/Patient"):
            return httpx.Response(
                200,
                json={
                    "resourceType": "Bundle",
                    "type": "searchset",
                    "entry": [{"search": {"mode": "match"}, "resource": _patient_res(patient_id)}],
                },
            )
        if path.endswith("/Observation"):
            return httpx.Response(
                200,
                json={
                    "resourceType": "Bundle",
                    "type": "searchset",
                    "entry": [{"search": {"mode": "match"}, "resource": o} for o in server_obs],
                },
            )
        return httpx.Response(200, json={"resourceType": "Bundle", "type": "searchset", "entry": []})

    return httpx.MockTransport(handler)


def test_run_sofa_404_and_409_before_completion(tmp_path: Path) -> None:
    client = TestClient(create_app(sessions_dir=tmp_path))
    assert client.get("/api/runs/missing-id/sofa").status_code == 404

    uploaded = client.post(
        "/api/runs",
        files={"file": ("chart.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")},
    )
    assert uploaded.status_code == 201
    run_id = uploaded.json()["run_id"]
    conflict = client.get(f"/api/runs/{run_id}/sofa")
    assert conflict.status_code == 409


def test_run_sofa_combined_vs_server_and_guideline_params(tmp_path: Path) -> None:
    pid = "pat-sofa-1"
    run_bundle = {
        "resourceType": "Bundle",
        "type": "collection",
        "entry": [
            {"resource": _patient_res(pid)},
            # Day 1 from run: Platelets 160 (0), Creatinine 1.0 (0)
            {"resource": _obs_res("obs-plt-d1", "777-3", 160.0, "10*3/uL", "2026-11-08T08:00:00Z")},
            {"resource": _obs_res("obs-cr-d1", "2160-0", 1.0, "mg/dL", "2026-11-08T08:00:00Z")},
            # Day 2 from run: SpO2 90% (no FiO2), Platelets 90 (SOFA-1: 2, SOFA-2: 2)
            {"resource": _obs_res("obs-spo2-d2", "59408-5", 90.0, "%", "2026-11-09T09:00:00Z")},
            {"resource": _obs_res("obs-plt-d2", "777-3", 90.0, "10*3/uL", "2026-11-09T09:00:00Z")},
        ],
    }
    server_obs = [
        # Duplicate of Day 1 platelets (must not double-count; run keeps precedence)
        _obs_res("obs-plt-d1", "777-3", 160.0, "10*3/uL", "2026-11-08T08:00:00Z"),
        # Server-only Day 2 creatinine 2.5 mg/dL (SOFA-1: 2, SOFA-2: 2)
        _obs_res("obs-cr-d2-srv", "2160-0", 2.5, "mg/dL", "2026-11-09T10:00:00Z"),
    ]
    app = create_app(
        sessions_dir=tmp_path,
        runner=_make_runner(run_bundle),
        fhir_base_url="http://fhir.test/fhir",
        fhir_transport=_mock_fhir_transport(pid, server_obs),
    )
    client = TestClient(app)

    created = client.post(
        "/api/runs",
        files={"file": ("chart.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")},
    )
    assert created.status_code == 201
    run_id = created.json()["run_id"]
    assert client.post(f"/api/runs/{run_id}/start").status_code == 202
    _wait_completed(client, run_id)

    # Combined (default): Day 1 = 0, Day 2 = Plt(2) + Cr(2) = 4 -> Sepsis-3 alert (+4 >= 2)
    resp = client.get(f"/api/runs/{run_id}/sofa")
    assert resp.status_code == 200
    report = SofaReport.model_validate(resp.json())
    assert report.source_mode == "combined"
    assert report.guideline == "sofa-1996-sepsis3"
    assert report.baseline_mode == "first_day"
    assert report.fhir_server.status == "ok"
    assert [d.date for d in report.days] == ["2026-11-08", "2026-11-09"]
    assert report.days[0].total_score == 0
    assert report.days[1].total_score == 4
    assert report.days[1].sepsis3_alert is True
    assert report.days[1].organs["coagulation"].evidence[0].source == "run"
    assert report.days[1].organs["renal"].evidence[0].source == "fhir_server"

    # Server-only: excludes run-only Day 2 platelets (only server Day 1 plt + Day 2 cr)
    resp_srv = client.get(f"/api/runs/{run_id}/sofa?source=server&baseline=zero")
    assert resp_srv.status_code == 200
    rep_srv = SofaReport.model_validate(resp_srv.json())
    assert rep_srv.source_mode == "server"
    assert rep_srv.baseline_mode == "zero"
    assert rep_srv.days[1].organs["coagulation"].score is None
    assert rep_srv.days[1].organs["renal"].score == 2
    assert rep_srv.days[1].total_score == 2

    # SOFA-2 + assume_room_air_fio2 scores Day 2 SpO2 90% / 0.21 = 428.6 -> Resp = 0 (measured!)
    resp_s2 = client.get(
        f"/api/runs/{run_id}/sofa?guideline=sofa-2-2025&assume_room_air_fio2=true&allow_spo2_fallback=true"
    )
    assert resp_s2.status_code == 200
    rep_s2 = SofaReport.model_validate(resp_s2.json())
    assert rep_s2.guideline == "sofa-2-2025"
    assert rep_s2.days[1].organs["respiration"].status == "measured"
    assert rep_s2.days[1].organs["respiration"].score == 0


def test_patient_sofa_server_only_without_local_run_and_404_when_disabled(tmp_path: Path) -> None:
    pid = "pat-server-only"
    server_obs = [
        _obs_res("obs-bil-1", "1975-2", 6.5, "mg/dL", "2026-11-10T07:00:00Z"),
    ]
    app_with_fhir = create_app(
        sessions_dir=tmp_path / "with_fhir",
        fhir_base_url="http://fhir.test/fhir",
        fhir_transport=_mock_fhir_transport(pid, server_obs),
    )
    client = TestClient(app_with_fhir)

    # Combined requires a local run -> 404
    assert client.get(f"/api/patients/{pid}/sofa?source=combined").status_code == 404

    # Server-only queries FHIR directly even without any local run -> 200
    resp = client.get(f"/api/patients/{pid}/sofa?source=server")
    assert resp.status_code == 200
    rep = SofaReport.model_validate(resp.json())
    assert rep.patient is not None and rep.patient.id == pid
    assert len(rep.days) == 1
    assert rep.days[0].organs["liver"].score == 3  # Bilirubin 6.5 mg/dL -> SOFA-1 liver = 3

    # Disabled FHIR server with no local run -> 404 even for source=server
    app_no_fhir = create_app(sessions_dir=tmp_path / "no_fhir")
    client_no_fhir = TestClient(app_no_fhir)
    assert client_no_fhir.get(f"/api/patients/{pid}/sofa?source=server").status_code == 404


def test_openapi_exposes_sofa_routes(tmp_path: Path) -> None:
    app = create_app(sessions_dir=tmp_path)
    schema = app.openapi()
    assert "/api/runs/{run_id}/sofa" in schema["paths"]
    assert "/api/patients/{patient_id}/sofa" in schema["paths"]
