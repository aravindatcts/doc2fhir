"""SQLite persistence for viewer run metadata and status (local file store holds PDFs & JSONs)."""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

RunStatus = Literal["uploaded", "processing", "completed", "failed"]


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class RunRecord:
    run_id: str
    filename: str
    status: RunStatus
    message: str
    pdf_path: Path
    created_at: str
    updated_at: str
    error: str | None = None
    page_count: int | None = None
    findings_count: int | None = None
    findings_path: Path | None = None
    bundle_path: Path | None = None
    report_path: Path | None = None


_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    status TEXT NOT NULL,
    message TEXT NOT NULL,
    error TEXT,
    page_count INTEGER,
    findings_count INTEGER,
    pdf_path TEXT NOT NULL,
    findings_path TEXT,
    bundle_path TEXT,
    report_path TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def _row_to_record(row: sqlite3.Row) -> RunRecord:
    return RunRecord(
        run_id=str(row["run_id"]),
        filename=str(row["filename"]),
        status=row["status"],
        message=str(row["message"]),
        error=row["error"],
        page_count=row["page_count"],
        findings_count=row["findings_count"],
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

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        return conn

    def recover_orphaned_runs(self) -> int:
        """Mark any runs left in `processing` from a prior crashed/restarted server as `failed`."""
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
        assert rec is not None
        return rec

    def get(self, run_id: str) -> RunRecord | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        return _row_to_record(row) if row is not None else None

    def list_all(self) -> list[RunRecord]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM runs ORDER BY created_at DESC, rowid DESC").fetchall()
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
                    findings_path = ?,
                    bundle_path = ?,
                    report_path = ?,
                    updated_at = ?
                WHERE run_id = ?
                """,
                (
                    page_count,
                    findings_count,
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
