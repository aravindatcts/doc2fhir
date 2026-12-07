"""Tests for the SQLite-backed FastAPI viewer backend (`doc2fhir-api`)."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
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


def test_token_protects_pdf_and_review_with_supported_preflight(
    sample_pdf: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    token = {"Authorization": "Bearer local-review-token"}
    client = TestClient(create_app(sessions_dir=tmp_path, api_token="local-review-token"))
    created = client.post(
        "/api/runs", files={"file": ("review.pdf", sample_pdf.read_bytes())}, headers=token
    ).json()
    base = f"/api/runs/{created['run_id']}"
    for suffix in ("/pdf", "/review"):
        assert client.get(f"{base}{suffix}").status_code == 401
    assert client.get(f"{base}/pdf", headers=token).headers.get("cache-control") == "no-store"
    assert client.get(f"{base}/pdf", headers=token).content == sample_pdf.read_bytes()
    with caplog.at_level("INFO", logger="doc2fhir_api.http"):
        client.get(f"{base}/pdf", headers=token)
    assert "route=/api/runs/{run_id}/pdf" in caplog.text
    assert created["run_id"] not in caplog.text
    preflight = client.options(
        f"{base}/review/example",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "PUT",
            "Access-Control-Request-Headers": "Authorization,Content-Type",
        },
    )
    assert preflight.status_code == 200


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


def test_review_decision_is_revisioned_and_controls_offline_export(sample_pdf: Path, tmp_path: Path) -> None:
    from doc2fhir_contracts import FindingKind, FindingsDocument, FindingStatus

    def review_runner(pdf: Path, out: Path) -> RunResult:
        result = run_pdf(pdf, out_dir=out)
        doc = FindingsDocument.model_validate_json(result.findings_path.read_text())
        labs = [f for f in doc.findings if f.kind == FindingKind.LAB and f.status == FindingStatus.ACCEPTED]
        changes = {
            lab.finding_id: reason
            for lab, reason in zip(labs[:2], ("llm_only", "specimen_quality:hemolyzed"), strict=True)
        }
        doc = doc.model_copy(
            update={
                "findings": [
                    f.model_copy(
                        update={"status": FindingStatus.NEEDS_REVIEW, "status_reason": changes[f.finding_id]}
                    )
                    if f.finding_id in changes
                    else f
                    for f in doc.findings
                ]
            }
        )
        result.findings_path.write_text(doc.model_dump_json(), encoding="utf-8")
        return result

    client = TestClient(create_app(sessions_dir=tmp_path, runner=review_runner))
    run_id = client.post("/api/runs", files={"file": ("review.pdf", sample_pdf.read_bytes())}).json()[
        "run_id"
    ]
    base = f"/api/runs/{run_id}"
    assert client.post(f"{base}/start").status_code == 202
    assert _wait_until_done(client, run_id)["status"] == "completed"
    review_response = client.get(f"{base}/review")
    assert review_response.status_code == 200
    review = review_response.json()
    assert review["revision"] == 0
    lab, unsafe = review["items"][:2]
    assert lab["can_accept"] and not unsafe["can_accept"]
    change = {
        "findings_revision": review["findings_revision"],
        "revision": 0,
        "decision": "accept",
        "reason": "Checked against PDF",
    }
    assert client.put(f"{base}/review/{unsafe['finding_id']}", json=change).status_code == 400
    saved = client.put(f"{base}/review/{lab['finding_id']}", json=change)
    assert saved.status_code == 200 and saved.json()["revision"] == 1
    assert client.put(f"{base}/review/{lab['finding_id']}", json=change).json() == saved.json()
    reject = {**change, "decision": "reject", "reason": "Specimen issue confirmed"}
    assert client.put(f"{base}/review/{unsafe['finding_id']}", json=reject).status_code == 409
    assert (
        client.put(f"{base}/review/{unsafe['finding_id']}", json={**reject, "revision": 1}).status_code == 200
    )

    restarted = TestClient(create_app(sessions_dir=tmp_path))
    assert restarted.get(f"{base}/review").json()["revision"] == 2
    request = {"findings_revision": review["findings_revision"], "revision": 2}
    report = restarted.post(f"{base}/review/export", json=request)
    assert report.status_code == 200
    exported = report.json()
    assert restarted.post(f"{base}/review/export", json=request).json() == exported
    outcomes = {
        o["finding_id"]: o
        for o in exported["conversion_report"]["outcomes"]
        if o["resource_type"] == "Observation"
    }
    assert outcomes[lab["finding_id"]]["status"] == "converted"
    assert outcomes[unsafe["finding_id"]]["status"] == "skipped"
    original = restarted.get(base).json()["findings"]["findings"]
    assert next(f for f in original if f["finding_id"] == lab["finding_id"])["status"] == "needs_review"


def test_failed_run_persists_and_orphaned_processing_recovers_on_startup(
    sample_pdf: Path, tmp_path: Path
) -> None:
    def failing_runner(_pdf: Path, _out: Path) -> RunResult:
        raise RuntimeError("Ollama unreachable at /private/local/path")

    client = TestClient(create_app(sessions_dir=tmp_path, runner=failing_runner))
    created = client.post(
        "/api/runs", files={"file": ("sample.pdf", sample_pdf.read_bytes(), "application/pdf")}
    ).json()
    run_id = created["run_id"]
    assert client.post(f"/api/runs/{run_id}/start").status_code == 202

    done = _wait_until_done(client, run_id)
    assert done["status"] == "failed"
    assert done["error"] == "extraction_failed"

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


def test_malformed_worker_artifact_finishes_as_failed(sample_pdf: Path, tmp_path: Path) -> None:
    def invalid_runner(_pdf: Path, out: Path) -> RunResult:
        path = out / "findings.json"
        path.write_text("broken JSON", encoding="utf-8")
        return RunResult(findings_path=path)

    client = TestClient(create_app(sessions_dir=tmp_path, runner=invalid_runner))
    created = client.post("/api/runs", files={"file": ("sample.pdf", sample_pdf.read_bytes())}).json()
    run_id = created["run_id"]
    assert client.post(f"/api/runs/{run_id}/start").status_code == 202
    done = _wait_until_done(client, run_id)
    assert done["status"] == "failed"
    assert done["error"] == "invalid_run_output"


def test_run_queue_rejects_work_beyond_capacity(sample_pdf: Path, tmp_path: Path) -> None:
    from threading import Event

    release = Event()

    def delayed_runner(_pdf: Path, _out: Path) -> RunResult:
        release.wait(timeout=5)
        raise RuntimeError("synthetic failure")

    with TestClient(
        create_app(sessions_dir=tmp_path, runner=delayed_runner, max_concurrent_runs=1, max_queued_runs=1)
    ) as client:
        ids = [
            client.post("/api/runs", files={"file": ("sample.pdf", sample_pdf.read_bytes())}).json()["run_id"]
            for _ in range(3)
        ]
        try:
            assert client.post(f"/api/runs/{ids[0]}/start").status_code == 202
            assert client.post(f"/api/runs/{ids[1]}/start").status_code == 202
            assert client.get(f"/api/runs/{ids[1]}").json()["message"] == "Queued for extraction."
            response = client.post(f"/api/runs/{ids[2]}/start")
            assert response.status_code == 503
            assert response.json()["detail"] == "run_queue_full"
            assert client.get(f"/api/runs/{ids[2]}").json()["status"] == "uploaded"
        finally:
            release.set()
        _wait_until_done(client, ids[1])
        assert client.post(f"/api/runs/{ids[2]}/start").status_code == 202
        _wait_until_done(client, ids[2])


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


def test_config_loads_from_env_file_and_process_env_overrides(tmp_path: Path) -> None:
    from doc2fhir_api.config import load_config

    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "# comment line",
                "DOC2FHIR_API_HOST=0.0.0.0",
                "DOC2FHIR_API_PORT=9001",
                "DOC2FHIR_CORS_ORIGINS=http://localhost:3000, http://localhost:5173",
                f"DOC2FHIR_SESSIONS_DIR={tmp_path / 'sessions'}",
                "DOC2FHIR_MAX_UPLOAD_BYTES=1024",
                "DOC2FHIR_FHIR_SERVER=none",
                "DOC2FHIR_FHIR_CACHE_TTL_S=15.5",
                "DOC2FHIR_OLLAMA_URL=http://127.0.0.1:11435",
                "DOC2FHIR_EXTRACT_MODEL=custom-extract",
                "DOC2FHIR_SUMMARY_MODEL=custom-summary",
                "DOC2FHIR_SUMMARY_TIMEOUT_S=120",
                "DOC2FHIR_SUMMARY_NUM_CTX=8192",
                "DOC2FHIR_SUMMARY_NUM_PREDICT=1024",
            ]
        )
        + "\n"
    )

    cfg = load_config(env_file, environ={"DOC2FHIR_API_PORT": "9099"})
    assert cfg.host == "0.0.0.0"
    assert cfg.port == 9099  # process env overrides .env
    assert cfg.cors_origins == ("http://localhost:3000", "http://localhost:5173")
    assert cfg.sessions_dir == tmp_path / "sessions"
    assert cfg.max_upload_bytes == 1024
    assert cfg.fhir_server is None
    assert cfg.fhir_cache_ttl_s == 15.5
    assert cfg.ollama_url == "http://127.0.0.1:11435"
    assert (cfg.extract_model, cfg.summary_model) == ("custom-extract", "custom-summary")
    assert (cfg.summary_timeout_s, cfg.summary_num_ctx, cfg.summary_num_predict) == (120, 8192, 1024)

    # create_app honors config.max_upload_bytes and config.sessions_dir
    client = TestClient(create_app(config=cfg))
    oversized = client.post(
        "/api/runs", files={"file": ("big.pdf", b"%PDF-" + b"0" * 2000, "application/pdf")}
    )
    assert oversized.status_code == 413

    # Dotfile PDF names are rejected with 400
    dotfile = client.post("/api/runs", files={"file": (".pdf", b"%PDF-1.4", "application/pdf")})
    assert dotfile.status_code == 400

    # Malformed numeric env var names the offending key clearly
    import pytest

    with pytest.raises(ValueError, match="DOC2FHIR_API_PORT"):
        load_config(None, environ={"DOC2FHIR_API_PORT": "not-a-port"})


def test_security_headers_bearer_auth_and_remote_bind_guard(tmp_path: Path) -> None:
    import pytest
    from doc2fhir_api.config import validate_bind_security

    # Remote bind without token fails closed; loopback or remote+token succeeds.
    with pytest.raises(ValueError, match="DOC2FHIR_API_TOKEN"):
        validate_bind_security("0.0.0.0", None)
    validate_bind_security("127.0.0.1", None)
    validate_bind_security("0.0.0.0", "secret-token")

    client = TestClient(create_app(sessions_dir=tmp_path, api_token="secret-token"))
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.headers["X-Content-Type-Options"] == "nosniff"
    assert health.headers["X-Frame-Options"] == "DENY"
    assert "X-Request-ID" in health.headers

    # Protected routes require Bearer token when configured.
    assert client.get("/api/runs").status_code == 401
    assert client.get("/api/runs", headers={"Authorization": "Bearer wrong"}).status_code == 401
    ok = client.get("/api/runs", headers={"Authorization": "Bearer secret-token"})
    assert ok.status_code == 200 and ok.json() == {"runs": []}


def test_runs_pagination_and_artifact_path_jail(sample_pdf: Path, tmp_path: Path) -> None:
    import pytest
    from doc2fhir_api.application.errors import NotFoundError
    from doc2fhir_api.infrastructure.artifact_store import LocalArtifactStore

    client = TestClient(create_app(sessions_dir=tmp_path))
    pdf_bytes = sample_pdf.read_bytes()
    for name in ("a.pdf", "b.pdf", "c.pdf"):
        resp = client.post("/api/runs", files={"file": (name, pdf_bytes, "application/pdf")})
        assert resp.status_code == 201

    page = client.get("/api/runs?limit=2&offset=1")
    assert page.status_code == 200
    assert page.headers["X-Total-Count"] == "3"
    assert len(page.json()["runs"]) == 2

    # Path jail rejects paths escaping base_dir
    store = LocalArtifactStore(tmp_path / "jailed")
    outside = tmp_path / "outside.pdf"
    outside.write_bytes(b"%PDF-1.4")
    with pytest.raises(NotFoundError):
        store.resolve_safe_path(outside)


def test_server_cache_evicts_oldest_entries_beyond_max_entries() -> None:
    import httpx
    from doc2fhir_api.fhir_source import ServerCache
    from doc2fhir_api.timeline import TimelinePatient

    calls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if req.url.path.rsplit("/", 1)[-1] in {"p1", "p2", "p3"}:
            pid = req.url.path.rsplit("/", 1)[-1]
            return httpx.Response(200, json={"resourceType": "Patient", "id": pid})
        return httpx.Response(200, json={"resourceType": "Bundle", "type": "searchset", "entry": []})

    cache = ServerCache(ttl_s=60.0, max_entries=2)
    transport = httpx.MockTransport(handler)
    cache.get_or_fetch("http://fhir.test/fhir", TimelinePatient(id="p1"), transport=transport)
    cache.get_or_fetch("http://fhir.test/fhir", TimelinePatient(id="p2"), transport=transport)
    cache.get_or_fetch("http://fhir.test/fhir", TimelinePatient(id="p3"), transport=transport)
    before = calls
    # p2 and p3 are still cached; p1 was evicted (LRU)
    snap_p2 = cache.get_or_fetch("http://fhir.test/fhir", TimelinePatient(id="p2"), transport=transport)
    assert snap_p2.cached is True and calls == before
    snap_p1 = cache.get_or_fetch("http://fhir.test/fhir", TimelinePatient(id="p1"), transport=transport)
    assert snap_p1.cached is False and calls > before
