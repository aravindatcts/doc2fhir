"""SQLite persistence adapter implementing `RunRepository`."""

from __future__ import annotations

import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path

from doc2fhir_api.application.errors import ConflictError
from doc2fhir_api.application.ports import RunRecord, RunStatus
from doc2fhir_api.application.review_service import ReviewDecision, ReviewDisposition


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    status TEXT NOT NULL,
    message TEXT NOT NULL,
    error TEXT,
    page_count INTEGER,
    findings_count INTEGER,
    patient_id TEXT,
    pdf_path TEXT NOT NULL,
    findings_path TEXT,
    bundle_path TEXT,
    report_path TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS review_decisions (
    run_id TEXT NOT NULL,
    findings_revision TEXT NOT NULL,
    revision INTEGER NOT NULL,
    finding_id TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('accept', 'reject')),
    reason TEXT NOT NULL,
    decided_at TEXT NOT NULL,
    PRIMARY KEY (run_id, findings_revision, revision)
);
"""


def _parse_status(raw: object) -> RunStatus:
    match str(raw):
        case "uploaded":
            return "uploaded"
        case "processing":
            return "processing"
        case "completed":
            return "completed"
        case "failed":
            return "failed"
        case _:
            return "failed"


def _row_to_record(row: sqlite3.Row) -> RunRecord:
    return RunRecord(
        run_id=str(row["run_id"]),
        filename=str(row["filename"]),
        status=_parse_status(row["status"]),
        message=str(row["message"]),
        error=row["error"],
        page_count=row["page_count"],
        findings_count=row["findings_count"],
        patient_id=row["patient_id"],
        pdf_path=Path(row["pdf_path"]),
        findings_path=Path(row["findings_path"]) if row["findings_path"] else None,
        bundle_path=Path(row["bundle_path"]) if row["bundle_path"] else None,
        report_path=Path(row["report_path"]) if row["report_path"] else None,
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


class RunStore:
    """Thread-safe SQLite store for PDF run records."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.executescript(_SCHEMA)
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(runs)").fetchall()}
            if "patient_id" not in cols:
                conn.execute("ALTER TABLE runs ADD COLUMN patient_id TEXT")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_runs_patient_id ON runs(patient_id)")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        return conn

    def recover_orphaned_runs(self) -> int:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE runs
                SET status = 'failed',
                    message = 'Extraction interrupted by server restart.',
                    error = 'Interrupted by server restart',
                    updated_at = ?
                WHERE status = 'processing'
                """,
                (now,),
            )
            return cur.rowcount

    def list_decisions(self, run_id: str, findings_revision: str) -> list[ReviewDecision]:
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT revision, finding_id, decision, reason, decided_at FROM review_decisions
                WHERE run_id = ? AND findings_revision = ? ORDER BY revision""",
                (run_id, findings_revision),
            ).fetchall()
        return [ReviewDecision(*row) for row in rows]

    def record_decision(
        self,
        run_id: str,
        findings_revision: str,
        revision: int,
        finding_id: str,
        decision: ReviewDisposition,
        reason: str,
    ) -> None:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            state = conn.execute("SELECT status FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if state is None or state["status"] != "completed":
                raise ConflictError("A completed extraction is required for review.")
            latest = conn.execute(
                """SELECT revision, finding_id, decision, reason FROM review_decisions
                WHERE run_id = ? AND findings_revision = ? ORDER BY revision DESC LIMIT 1""",
                (run_id, findings_revision),
            ).fetchone()
            if latest is not None and tuple(latest) == (revision + 1, finding_id, decision, reason):
                return  # the client is retrying the last write after losing its response
            if (latest["revision"] if latest is not None else 0) != revision:
                raise ConflictError("The review changed. Reload it before saving.")
            conn.execute(
                """INSERT INTO review_decisions
                (run_id, findings_revision, revision, finding_id, decision, reason, decided_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (run_id, findings_revision, revision + 1, finding_id, decision, reason, _utc_now()),
            )

    def create(self, *, run_id: str, filename: str, pdf_path: Path, message: str) -> RunRecord:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO runs (
                    run_id, filename, status, message, pdf_path, created_at, updated_at
                ) VALUES (?, ?, 'uploaded', ?, ?, ?, ?)
                """,
                (run_id, filename, message, str(pdf_path), now, now),
            )
        rec = self.get(run_id)
        if rec is None:
            raise RuntimeError(f"Inserted run {run_id!r} could not be read back from SQLite.")
        return rec

    def get(self, run_id: str) -> RunRecord | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        return _row_to_record(row) if row is not None else None

    def count_all(self) -> int:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM runs").fetchone()
        return int(row["n"]) if row is not None else 0

    def list_all(self, *, limit: int | None = None, offset: int = 0) -> list[RunRecord]:
        with self._lock, self._connect() as conn:
            if limit is not None:
                rows = conn.execute(
                    "SELECT * FROM runs ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?",
                    (limit, offset),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM runs ORDER BY created_at DESC, rowid DESC").fetchall()
        return [_row_to_record(r) for r in rows]

    def list_completed_for_patient(self, patient_id: str) -> list[RunRecord]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM runs
                WHERE status = 'completed' AND (patient_id = ? OR patient_id IS NULL)
                ORDER BY created_at DESC, rowid DESC
                """,
                (patient_id,),
            ).fetchall()
        return [_row_to_record(r) for r in rows]

    def mark_processing(self, run_id: str, *, message: str) -> RunRecord | None:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE runs
                SET status = 'processing',
                    message = ?,
                    error = NULL,
                    updated_at = ?
                WHERE run_id = ? AND status != 'processing'
                """,
                (message, now, run_id),
            )
            if cur.rowcount == 0:
                return None
        return self.get(run_id)

    def update_message(self, run_id: str, message: str) -> None:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE runs SET message = ?, updated_at = ? WHERE run_id = ? AND status = 'processing'",
                (message, now, run_id),
            )

    def mark_completed(
        self,
        run_id: str,
        *,
        findings_path: Path,
        bundle_path: Path | None,
        report_path: Path | None,
        page_count: int | None,
        findings_count: int | None,
        patient_id: str | None = None,
    ) -> None:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE runs
                SET status = 'completed',
                    message = 'Completed.',
                    error = NULL,
                    page_count = ?,
                    findings_count = ?,
                    patient_id = ?,
                    findings_path = ?,
                    bundle_path = ?,
                    report_path = ?,
                    updated_at = ?
                WHERE run_id = ?
                """,
                (
                    page_count,
                    findings_count,
                    patient_id,
                    str(findings_path),
                    str(bundle_path) if bundle_path else None,
                    str(report_path) if report_path else None,
                    now,
                    run_id,
                ),
            )

    def mark_failed(self, run_id: str, *, error: str) -> None:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE runs
                SET status = 'failed',
                    message = 'Extraction failed.',
                    error = ?,
                    updated_at = ?
                WHERE run_id = ?
                """,
                (error, now, run_id),
            )
