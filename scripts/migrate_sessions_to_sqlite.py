"""One-time idempotent migration: import existing out/viewer_sessions/<run_id>/ folders into runs.db.

Usage:
    uv run python scripts/migrate_sessions_to_sqlite.py
    uv run python scripts/migrate_sessions_to_sqlite.py --sessions-dir out/viewer_sessions
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from doc2fhir_api.app import DEFAULT_SESSIONS_DIR, UPLOADED_MESSAGE
from doc2fhir_api.store import RunStore


@dataclass(frozen=True)
class MigrationSummary:
    imported_completed: int
    imported_uploaded: int
    skipped_existing: int
    skipped_invalid: int


def _iso_mtime(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def migrate_sessions(sessions_dir: Path = DEFAULT_SESSIONS_DIR) -> MigrationSummary:
    base = Path(sessions_dir)
    store = RunStore(base / "runs.db")

    imported_completed = 0
    imported_uploaded = 0
    skipped_existing = 0
    skipped_invalid = 0

    if not base.exists():
        return MigrationSummary(0, 0, 0, 0)

    for entry in sorted(base.iterdir()):
        if not entry.is_dir():
            continue
        run_id = entry.name
        if store.get(run_id) is not None:
            skipped_existing += 1
            continue

        pdfs = sorted(entry.glob("*.pdf"))
        if not pdfs:
            skipped_invalid += 1
            continue

        pdf_path = pdfs[0]
        stem = pdf_path.stem
        findings_path = entry / f"{stem}.findings.json"
        bundle_path = entry / f"{stem}.bundle.json"
        report_path = entry / f"{stem}.conversion-report.json"

        store.create(
            run_id=run_id,
            filename=pdf_path.name,
            pdf_path=pdf_path,
            message=UPLOADED_MESSAGE,
        )

        created_ts = _iso_mtime(pdf_path)
        if findings_path.exists():
            try:
                parsed = json.loads(findings_path.read_text())
                page_count = parsed.get("source", {}).get("page_count")
                findings_count = len(parsed.get("findings", []))
                store.mark_completed(
                    run_id,
                    findings_path=findings_path,
                    bundle_path=bundle_path if bundle_path.exists() else None,
                    report_path=report_path if report_path.exists() else None,
                    page_count=page_count,
                    findings_count=findings_count,
                )
                updated_ts = _iso_mtime(findings_path)
                with store._lock, store._connect() as conn:  # noqa: SLF001 - preserve original file timestamps
                    conn.execute(
                        "UPDATE runs SET created_at = ?, updated_at = ? WHERE run_id = ?",
                        (created_ts, updated_ts, run_id),
                    )
                imported_completed += 1
                continue
            except (OSError, ValueError):
                pass

        with store._lock, store._connect() as conn:  # noqa: SLF001 - preserve original file timestamps
            conn.execute(
                "UPDATE runs SET created_at = ?, updated_at = ? WHERE run_id = ?",
                (created_ts, created_ts, run_id),
            )
        imported_uploaded += 1

    return MigrationSummary(
        imported_completed=imported_completed,
        imported_uploaded=imported_uploaded,
        skipped_existing=skipped_existing,
        skipped_invalid=skipped_invalid,
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Migrate existing viewer_sessions folders into SQLite runs.db.")
    ap.add_argument("--sessions-dir", type=Path, default=DEFAULT_SESSIONS_DIR)
    args = ap.parse_args(argv)
    s = migrate_sessions(args.sessions_dir)
    print(
        f"Migrated {args.sessions_dir}: {s.imported_completed} completed, {s.imported_uploaded} uploaded, "
        f"{s.skipped_existing} already in DB, {s.skipped_invalid} skipped (no PDF)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
