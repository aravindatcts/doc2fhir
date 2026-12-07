# Spec Delta: Runs Dashboard & SQLite Persistence

Status: implemented

## Objective

Add a **Dashboard** home screen to `apps/viewer` backed by a local **SQLite database** (`packages/api`) so reviewers can see all submitted PDFs (currently running and completed/failed) across server restarts, upload new PDFs, monitor live status via 5-second polling, and click **Open** on any completed file to launch the existing 3-pane viewer (PDF + Extracted Information + Bottom FHIR Inspector).

## Current Behavior

In [SPEC-viewer.md](SPEC-viewer.md):
- `packages/api/src/doc2fhir_api/app.py` stores run records in an in-memory Python dictionary (`runs: dict[str, _RunRecord]`). Restarting `doc2fhir-api` loses all run history even though files remain on disk in `out/viewer_sessions/<run_id>/`.
- There is no `GET /api/runs` list endpoint.
- `apps/viewer` opens directly into an empty 3-pane workspace and can only track one uploaded file at a time in component state.

## New Behavior

### 1. Database Persistence (`packages/api/src/doc2fhir_api/store.py`)
- Use Python's standard-library **`sqlite3`** (zero new dependencies) at `<sessions_dir>/runs.db` (default `out/viewer_sessions/runs.db`), with WAL mode enabled for safe concurrent reads/writes.
- **Schema (`runs` table):**
  - `run_id TEXT PRIMARY KEY`
  - `filename TEXT NOT NULL`
  - `status TEXT NOT NULL` (`uploaded` | `processing` | `completed` | `failed`)
  - `message TEXT NOT NULL` (latest live progress message)
  - `error TEXT`
  - `page_count INTEGER`
  - `findings_count INTEGER`
  - `pdf_path TEXT NOT NULL` (local file store path)
  - `findings_path TEXT`
  - `bundle_path TEXT`
  - `report_path TEXT`
  - `created_at TEXT NOT NULL` (ISO-8601 UTC)
  - `updated_at TEXT NOT NULL` (ISO-8601 UTC)
- **Startup recovery:** On `create_app()` startup, any rows left in `status = 'processing'` from a previous crashed/restarted server are marked `status = 'failed'` with `error = 'Interrupted by server restart'` so they never spin indefinitely (Decision 0003: flag, never leave stuck).
- **Local file store:** Uploaded PDFs and generated `.findings.json`, `.bundle.json`, and `.conversion-report.json` remain stored under `<sessions_dir>/<run_id>/`.

### 2. API Endpoint Additions (`packages/api/src/doc2fhir_api/app.py`)
- **`GET /api/runs`:** Returns `{ "runs": [...] }` ordered by `created_at DESC`, with summary metadata for each run (`run_id`, `filename`, `status`, `message`, `error`, `page_count`, `findings_count`, `created_at`, `updated_at`, `pdf_url`) — lightweight (does not inline full `findings`/`bundle` JSON in the list).
- **`POST /api/runs`:** Validates and saves the uploaded PDF to the local file store, inserts a new `uploaded` row into SQLite, and returns `201 Created` (extraction does **not** start until triggered).
- **`POST /api/runs/{run_id}/start`:** Transitions an `uploaded` (or `failed`) run to `processing`, starts the background LLM + FHIR conversion thread (which updates `message`, `status`, `page_count`, `findings_count`, and artifact paths in SQLite), and returns `202 Accepted` (`409 Conflict` if already `processing`).
- **`GET /api/runs/{run_id}`:** Reads the row from SQLite; when `status == "completed"`, loads `findings`, `bundle`, and `conversion_report` from the local file store paths and returns the full payload.
- **`GET /api/runs/{run_id}/pdf`:** Reads `pdf_path` from SQLite and streams the local PDF.

### 3. Dashboard Screen & Navigation (`apps/viewer`)
- **Default Landing View — Dashboard (`src/components/Dashboard.tsx`):**
  - **Upload PDF** button at the top of the dashboard (submits to `POST /api/runs` and adds the file as `uploaded` with a **Start Extraction** button).
  - **Ready to Extract (`uploaded`)** and **Running Now (`processing`)** sections: uploaded files have a **Start Extraction** button (`POST /api/runs/{run_id}/start`); running files show filename, live progress `message`, submission timestamp, and an active indicator ("File will be available in a few minutes…").
  - **Submitted / Completed & Failed Files section:** Lists all `completed` runs (with an **Open** button) and `failed` runs (with a red `failed` badge, error reason, and **Retry Extraction** button), showing filename, status badge, page count, findings count, and timestamp.
  - **Auto-polling (5 s):** Dashboard automatically polls `GET /api/runs` every **5 seconds** whenever at least one run has `status === "processing"` (and stops polling when all runs are settled).
- **Clicking "Open" → 3-Pane Viewer:**
  - Fetches `GET /api/runs/{run_id}` and switches into the existing 3-pane viewer (Source PDF + Extracted Information with Patient card + resizable Bottom FHIR Inspector with Summary/Graph/Raw JSON).
  - Top bar includes a **"← Dashboard"** button to return to the dashboard without losing any stored runs.
  - URL hash / query sync (e.g. `?run=<run_id>`) so refreshing the browser keeps the opened file loaded.

## Success Criteria

1. **Persistence across restarts:** Uploading a PDF, letting it finish, and creating a fresh `create_app(sessions_dir=...)` instance still lists the run in `GET /api/runs`, loads its full payload in `GET /api/runs/{run_id}`, and streams its PDF in `GET /api/runs/{run_id}/pdf`.
2. **Orphan recovery:** A row left as `processing` in SQLite before app startup is marked `failed` (`Interrupted by server restart`) when `create_app()` initializes.
3. **Dashboard UI:** Opening `apps/viewer` shows the Dashboard with **Running Now** and **Submitted Files** lists, supports uploading a PDF directly, polls every 5 seconds while any file is running, and transitions rows to completed automatically.
4. **Open → 3-Pane Viewer:** Clicking **Open** on a completed file loads the full 3-pane viewer (PDF, Extracted + Patient Info, Bottom FHIR Summary/Graph/Raw JSON), and clicking **← Dashboard** returns to the dashboard.
5. **All checks pass:** Python (`ruff`, `mypy`, `lint-imports`, `pytest` including new persistence tests) and frontend (`typecheck`, `vitest`, `vite build`) all pass cleanly.

## Boundaries

- **Always:** Keep database files (`runs.db`) and uploaded files under git-ignored `out/viewer_sessions/`; use parameterized SQL queries only (no string interpolation); keep synthetic data only (zero PHI).
- **Ask first:** Using PostgreSQL/SQLAlchemy instead of stdlib `sqlite3` (V1 proposes zero-dependency `sqlite3`).
- **Never:** Delete user data on the shared HAPI server or commit `out/` / `.db` files to git.

## Out of Scope (Deferred)

- **Deleting or re-running files from the dashboard** — deferred to V2.
- **Multi-user authentication / PostgreSQL migration** — deferred to production-readiness milestone.

## Approved Decisions

- **Database engine:** Python stdlib SQLite (`out/viewer_sessions/runs.db`).
- **Failed runs:** Shown in the dashboard with a red `failed` badge, error message, and retry button.
- **Separate Upload & Start Extraction actions:** Uploading stores the PDF as `uploaded`; clicking **Start Extraction** triggers `POST /api/runs/{run_id}/start`.
