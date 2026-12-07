"""Tests for the SQLite-backed FastAPI viewer backend (`doc2fhir-api`)."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from doc2fhir_api.app import PROCESSING_MESSAGE, UPLOADED_MESSAGE, create_app
from doc2fhir_api.store import RunStore
from doc2fhir_cli.cli import RunResult, run_pdf
from fastapi.testclient import TestClient


def _wait_until_done(client: TestClient, run_id: str, timeout_s: float = 5.0) -> dict[str, object]:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        resp = client.get(f"/api/runs/{run_id}")
        assert resp.status_code == 200
        data: dict[str, object] = resp.json()
        if data["status"] != "processing":
            return data
        time.sleep(0.02)
    raise AssertionError(f"Run {run_id} did not finish within {timeout_s}s")


def test_health_and_404(tmp_path: Path) -> None:
    client = TestClient(create_app(sessions_dir=tmp_path))
    assert client.get("/api/health").json() == {"status": "ok"}
    assert client.get("/api/runs").json() == {"runs": []}
    assert client.get("/api/runs/does-not-exist").status_code == 404
    assert client.post("/api/runs/does-not-exist/start").status_code == 404
    assert client.get("/api/runs/does-not-exist/pdf").status_code == 404


def test_upload_rejects_non_pdf_and_oversized(tmp_path: Path) -> None:
    client = TestClient(create_app(sessions_dir=tmp_path, max_upload_bytes=128))
    bad = client.post("/api/runs", files={"file": ("notes.txt", b"not a pdf", "text/plain")})
    assert bad.status_code == 400

    big = client.post("/api/runs", files={"file": ("big.pdf", b"%PDF-" + b"0" * 200, "application/pdf")})
    assert big.status_code == 413


def test_upload_then_start_and_persist_across_restart(sample_pdf: Path, tmp_path: Path) -> None:
    gate = threading.Event()

    def fast_runner(pdf_path: Path, out_dir: Path) -> RunResult:
        gate.wait(timeout=5.0)
        return run_pdf(pdf_path, out_dir=out_dir, use_llm=False, load=False)

    client = TestClient(create_app(sessions_dir=tmp_path, runner=fast_runner))
    pdf_bytes = sample_pdf.read_bytes()

    # 1. Upload only -> 201 Created, status == "uploaded" (extraction not started yet)
    post_resp = client.post("/api/runs", files={"file": ("sample.pdf", pdf_bytes, "application/pdf")})
    assert post_resp.status_code == 201
    created = post_resp.json()
    run_id = created["run_id"]
    assert created["status"] == "uploaded"
    assert created["message"] == UPLOADED_MESSAGE

    # 2. Start extraction -> 202 Accepted, status == "processing"
    start_resp = client.post(f"/api/runs/{run_id}/start")
    assert start_resp.status_code == 202
    assert start_resp.json()["status"] == "processing"
    assert start_resp.json()["message"] == PROCESSING_MESSAGE

    # Starting again while processing returns 409 Conflict
    assert client.post(f"/api/runs/{run_id}/start").status_code == 409

    # Release worker and wait for completion
    gate.set()
    done = _wait_until_done(client, run_id)
    assert done["status"] == "completed"
    assert isinstance(done["findings"], dict)
    assert isinstance(done["bundle"], dict)
    assert isinstance(done["conversion_report"], dict)
    assert isinstance(done["page_count"], int) and done["page_count"] > 0
    assert isinstance(done["findings_count"], int) and done["findings_count"] > 0

    # 3. Simulate server restart: fresh create_app reads persisted runs from SQLite + local disk
    restarted_client = TestClient(create_app(sessions_dir=tmp_path))
    listed = restarted_client.get("/api/runs").json()["runs"]
    assert len(listed) == 1
    assert listed[0]["run_id"] == run_id and listed[0]["status"] == "completed"

    reopened = restarted_client.get(f"/api/runs/{run_id}").json()
    assert reopened["status"] == "completed"
    assert isinstance(reopened["findings"], dict)
    assert restarted_client.get(f"/api/runs/{run_id}/pdf").content == pdf_bytes


def test_failed_run_persists_and_orphaned_processing_recovers_on_startup(
    sample_pdf: Path, tmp_path: Path
) -> None:
    def failing_runner(_pdf: Path, _out: Path) -> RunResult:
        raise RuntimeError("Ollama unreachable")

    client = TestClient(create_app(sessions_dir=tmp_path, runner=failing_runner))
    created = client.post(
        "/api/runs", files={"file": ("sample.pdf", sample_pdf.read_bytes(), "application/pdf")}
    ).json()
    run_id = created["run_id"]
    assert client.post(f"/api/runs/{run_id}/start").status_code == 202

    done = _wait_until_done(client, run_id)
    assert done["status"] == "failed"
    assert "Ollama unreachable" in str(done["error"])

    # Simulate an orphaned `processing` row left behind by a crash before restart
    store = RunStore(tmp_path / "runs.db")
    orphan_pdf = tmp_path / "orphan.pdf"
    orphan_pdf.write_bytes(sample_pdf.read_bytes())
    store.create(run_id="orphan123", filename="orphan.pdf", pdf_path=orphan_pdf, message=UPLOADED_MESSAGE)
    store.mark_processing("orphan123", message=PROCESSING_MESSAGE)

    restarted = TestClient(create_app(sessions_dir=tmp_path))
    orphan = restarted.get("/api/runs/orphan123").json()
    assert orphan["status"] == "failed"
    assert "Interrupted by server restart" in str(orphan["error"])


def test_migrate_existing_sessions_is_idempotent(sample_pdf: Path, tmp_path: Path) -> None:
    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location(
        "migrate_sessions_to_sqlite",
        Path(__file__).resolve().parents[1] / "scripts" / "migrate_sessions_to_sqlite.py",
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)

    # Create one completed legacy session folder and one uploaded-only legacy session folder
    done_dir = tmp_path / "legacy-done"
    done_dir.mkdir()
    done_pdf = done_dir / "sample.pdf"
    done_pdf.write_bytes(sample_pdf.read_bytes())
    run_pdf(done_pdf, out_dir=done_dir, use_llm=False, load=False)

    up_dir = tmp_path / "legacy-up"
    up_dir.mkdir()
    (up_dir / "pending.pdf").write_bytes(sample_pdf.read_bytes())

    first = mod.migrate_sessions(tmp_path)
    assert (first.imported_completed, first.imported_uploaded, first.skipped_existing) == (1, 1, 0)

    # Second run skips both cleanly
    second = mod.migrate_sessions(tmp_path)
    assert (second.imported_completed, second.imported_uploaded, second.skipped_existing) == (0, 0, 2)

    client = TestClient(create_app(sessions_dir=tmp_path))
    by_id = {r["run_id"]: r for r in client.get("/api/runs").json()["runs"]}
    assert by_id["legacy-done"]["status"] == "completed"
    assert by_id["legacy-up"]["status"] == "uploaded"
