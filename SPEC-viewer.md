# Spec: Side-by-Side PDF, Extraction & FHIR Viewer — V1

## Objective

Build an interactive web application (`apps/viewer`) backed by a local Python API (`packages/api`) that lets a reviewer upload a synthetic clinical PDF, run `doc2fhir` live, and inspect the source PDF, extracted findings, and resulting FHIR R4 resources together in one workspace.

### Core User Capabilities
1. **PDF Upload & Async LLM Pipeline Execution (with 5-Second Polling):**
   - `POST /api/runs` saves the PDF locally and returns `201 Created` with the `uploaded` state. `POST /api/runs/{run_id}/start` returns `202 Accepted` and submits rules + configured model extraction and offline FHIR conversion. A queued run reports `processing` with a queue message. A full queue returns `503` with `detail: "run_queue_full"`.
   - The React UI polls `GET /api/runs/{run_id}` every **5 seconds**, displaying a non-blocking status banner/state ("File will be available in a few minutes...") while `status === "processing"`. Once `status === "completed"`, the response delivers `findings.json`, `bundle.json`, `conversion-report.json`, and `pdf_url`, and the 3-pane viewer loads automatically. If `status === "failed"`, the UI shows the error message cleanly.
2. **Side-by-Side Workspace (Top Split):**
   - **Left Pane — PDF Viewer:** Renders the PDF page-by-page using `pdfjs-dist` with zoom/page controls and a normalized `[0, 1]` bounding-box highlight overlay aligned to `Citation.bboxes`.
   - **Right Pane — Extracted Information (Page-Synced):** Shows the extracted findings (`Observation` labs/vitals, `Condition` diagnoses, meds/procedures, status badges, channel/reconciliation tags, and page issues) for the currently viewed PDF page (with an option to view all pages).
3. **Select Extracted Text → Highlight in PDF:**
   - Clicking a finding or selecting text inside the extracted information pane highlights the corresponding `Citation.bboxes` on the PDF canvas, scrolls/navigates to the cited page, and activates the linked FHIR resource(s) in the bottom pane.
4. **Full-Text Search in PDF → Bidirectional Highlighting:**
   - A search bar queries across all pages of the PDF (using `pdfjs-dist` text content and extracted finding quotes/labels), highlights all matching text/regions in the PDF with next/previous match navigation, and simultaneously highlights/filters the corresponding extracted findings in the right pane and FHIR resources in the bottom pane.
5. **Bottom Pane — FHIR Resource Inspector:**
   - Collapsible/resizable bottom drawer showing the FHIR R4 resource(s) (`Observation`, `Condition`, `Provenance`, `DocumentReference`, `Patient`) from `bundle.json` corresponding to the selected finding, active page, or search match.
   - Displays both a structured summary (resourceType, id, code, value/unit, `meta.source`, `meta.tag`, `evidence-citation` extension) and a raw formatted JSON tab.
6. **Patient Timeline API (`GET /api/runs/{run_id}/timeline`):**
   - Built for one completed run (`409` while uploaded/processing, `404` for an unknown run or missing bundle).
   - Combines the run's `bundle.json` with the patient's resources on the FHIR server (`doc2fhir-api --fhir-server URL`,
     default `http://localhost:8080/fhir`; `--no-fhir-server` for bundle only). The server is only read (GET): the
     patient by the run's Patient id, then Observation, Condition, Encounter, Procedure, Medication*, DiagnosticReport,
     Immunization and AllergyIntolerance with `patient=<id>`, up to 1000 per type (`truncated` beyond that).
   - The same `Type/id` in both places shows the run's copy, with `sources: ["run", "fhir_server"]`; a differing server
     copy is reported as `server_copy_differs`. Server-only resources without a page citation have `cited: false`.
     Other server patients with the same MRN are reported (`same_mrn_other_patient_on_server`), never merged.
     Server resources that cite this run's own document but are not in the run (an earlier extraction of the same
     PDF) go to `superseded` with a reason, not onto the timeline or into a series (`superseded_server_resources`).
     An unreachable server gives `sources.fhir_server.status: "unavailable"` and the bundle-only timeline.
   - Response: `patient`, `sources`, `range`, `days` (events grouped by the date as written, in wall-clock order),
     `series` (numeric Observations per code, plus infusion rates per drug; different units are separate series,
     `mixed_units_split`), `undated` (with a reason, never placed on a guessed day), `spans` and `issues`. Each event carries its citations (page, quote,
     bboxes), `time_precision` (`year | month | date | local_datetime | datetime`) and the field the time came from.
     Time zones are not converted. TypeScript types: `TimelineResponse` in `src/types/contracts.ts`;
     client: `fetchTimeline(runId)`.
   - `spans` feed the **lanes** panel (Location / Medications / Problems) on one shared time axis with the trends.
     A `mentions` span (a condition, or a drug's administrations) runs from the first to the last dated mention and
     is labelled "documented …", never "active". Conditions group by code and verification status; drugs by code
     only. A `stated_period` span (a stay from `Encounter.location`) ends only where the source states an end; otherwise it is drawn
     open and says "end not stated". Each mention is a mark that selects its event. The day list keeps every
     mention.
   - **Printed flags and ranges.** Lab results carry `interpretation` (the printed H/L/HH/LL/A), `reference_range`
     (as printed, in the result's unit), and `flag` (`high | low | abnormal`) with `flag_basis`:
     - `printed`: the report prints the flag.
     - `range`: computed; the value is outside the range printed for the same test and unit.

     Series carry `reference_range` (no band when the report prints different ranges: `reference_ranges_differ`),
     and points carry `flag` / `flag_basis`. Trend tiles label and shade the documented reference limits. The latest
     or selected result shows its distance beyond the applicable limit in the reported unit. Hovering a point or
     using the arrow keys shows that result's limits and comparison. When reports give different limits, each
     result uses its own documented range. Computed flags are labeled and flagged values use an icon and letter
     (▲ H / ▼ L).
   - **Unit conversion.** A series written in different units is converted only when the conversion is exact
     (°F↔°C, lb↔kg, g↔kg), into the majority unit:
     - points keep `original_value` and `original_unit`;
     - the series lists `converted_from`;
     - issue `units_converted`.

     Any other mix stays split (`mixed_units_split`).
   - **Review.** `review`: findings held for review (`needs_review` in findings.json), with `reason`. Their id is
     `Finding/<finding_id>`. They are listed apart ("Awaiting review") and drawn as marks only (`basis: "marks"`)
     in `review` lane rows. They are never placed on a day, in a trend or in a lane bar.
   - **Server read.** Resource types are read in parallel (5 at a time) and cached per server and patient for
     60 s (`--fhir-cache-ttl`). `?refresh=true` bypasses the cache, and failed reads are never cached.
     `sources.fhir_server` reports `fetched_at` and `cached`. The Refresh button sends `refresh=true`.
   - `runs`: the runs (documents) the timeline was built from.
7. **Patient timeline across documents (`GET /api/patients/{patient_id}/timeline`):** one timeline from every
   completed run whose bundle has this Patient id.
   - Each document (by SHA-256) counts once, from its latest run; issue `earlier_run_of_same_document_skipped`.
   - `404` when there is no completed run for the patient. Same response shape; `run_id` is `patient:<id>`.
   - The UI scope switch reads "This document / All documents for patient".
8. **Clinical-course summary (`POST` / `GET /api/runs/{run_id}/summary`; decision 0008):**
   - A model (default `medgemma2:e4b` on local Ollama; `--summary-model`, `--ollama-url`) writes sentences from
     the run's dated timeline events only. Each sentence cites event ids.
   - The server rejects any sentence whose times, dates, numbers or named catalog concepts are not in the events
     it cites.
   - The result (`ClinicalSummary`: `status`, `sentences[]` with `accepted` and `reasons`, counts, `notice`) is
     stored as `clinical-summary.json`.
   - Status codes:
     - `POST`: `409` while the run is not complete or a summary is already running.
     - `GET`: `404` until a summary has been written.
   - The UI "Clinical course" panel shows:
     - the notice;
     - accepted sentences, with event chips that select the event;
     - rejected sentences with reasons, behind a disclosure.

---

## Tech Stack

- **Frontend (`apps/viewer`):**
  - React 19 + TypeScript 5 (`strict: true`)
  - Vite 6 (dev server with `/api` proxy to local Python backend)
  - `pdfjs-dist` (PDF canvas rendering + text layer for search & highlight alignment)
  - Vitest + `@testing-library/react` + `@testing-library/jest-dom` + `jsdom` (unit/component tests)
  - ESLint + Prettier (or TypeScript `tsc --noEmit` + ESLint)
- **Local API Backend (`packages/api`, workspace member in `pyproject.toml`):**
  - Python 3.11+ (managed via `uv` workspace)
  - FastAPI + Uvicorn + `python-multipart` (for PDF file upload)
  - Calls `doc2fhir_cli.cli.run_pdf` (preserving strict `doc2fhir_extract` / `doc2fhir_fhir` independence enforced by `import-linter`)
  - Stores uploaded PDFs and run artifacts in a local session directory (git-ignored, e.g. `out/viewer_sessions/<session_id>/`)

---

## Commands

```bash
# Backend API (from repo root)
uv sync
uv run doc2fhir-api --host 127.0.0.1 --port 8000
uv run pytest tests/test_api.py
uv run ruff check . && uv run ruff format --check . && uv run mypy packages tests && uv run lint-imports

# Frontend React app (from apps/viewer/)
npm install
npm run dev          # Vite dev server on http://localhost:5173 (proxies /api -> http://127.0.0.1:8000)
npm run build        # Production build (tsc -b && vite build)
npm run typecheck    # tsc --noEmit
npm run lint         # eslint src
npm test             # vitest run
```

---

## Project Structure

```text
packages/api/
  pyproject.toml                          # doc2fhir-api workspace package (depends on doc2fhir, fastapi, uvicorn, python-multipart)
  src/doc2fhir_api/
    __init__.py
    app.py                                # FastAPI app: POST /api/runs, GET /api/runs/{id}, GET /api/runs/{id}/pdf, GET /api/runs/{id}/timeline, GET /api/patients/{id}/timeline, GET/POST /api/runs/{id}/summary, GET /api/health
    timeline.py                           # patient timeline: FHIR resources -> days, events, series, undated (pure)
    fhir_source.py                        # read-only (GET) fetch of the patient's resources from the FHIR server (parallel, short cache)
    summary.py                            # clinical-course summary: prompt from timeline events, sentence checks, model adapters
    cli.py                                # `doc2fhir-api` uvicorn entry point

apps/viewer/
  package.json
  tsconfig.json
  vite.config.ts                          # Dev proxy `/api` -> `http://127.0.0.1:8000`
  index.html
  src/
    main.tsx
    App.tsx                               # Main 3-pane layout (top split: PDF + Extracted; bottom: FHIR Inspector)
    types/
      contracts.ts                        # TypeScript interfaces matching findings.json, bundle.json, conversion-report.json
    api/
      client.ts                           # uploadPdf(), fetchRun(), pdfUrl()
    lib/
      highlighting.ts                     # Map finding selection / text selection / search hits -> normalized PDF BBox overlays & FHIR ids
      search.ts                           # Full-text search across PDF page texts + extracted findings
    components/
      TopBar.tsx                          # PDF upload button, pipeline toggles, global PDF search bar + match nav
      PdfPane.tsx                         # pdfjs-dist canvas renderer + SVG/div BBox highlight overlay + page/zoom controls
      ExtractedPane.tsx                   # Page-synced findings list, status/channel filters, text-selection listener
      FhirPane.tsx                        # Bottom drawer: linked FHIR resources (Summary + Raw JSON + Provenance)
    styles/
      app.css                             # Clean responsive layout & highlight styling
  src/__tests__/
    highlighting.test.ts                  # Unit tests for selection -> BBox & FHIR linking
    search.test.ts                        # Unit tests for PDF + findings bidirectional search
    App.test.tsx                          # Component tests for 3-pane interactions

tests/
  test_api.py                             # FastAPI TestClient tests (upload synthetic PDF -> findings + bundle + PDF stream)
```

---

## Code Style

- **Python (`packages/api`):** `from __future__ import annotations`, strict `mypy`, `ruff` (`line-length = 110`).
- **TypeScript (`apps/viewer`):** `strict: true`, explicit prop and contract types, pure helper functions in `src/lib/` separated from React components.

Example (`src/lib/highlighting.ts`):

```ts
export interface PdfHighlight {
  page: number;
  x0: number;
  y0: number;
  x1: number;
  y1: number;
  kind: "selected" | "search";
  findingId?: string;
}

export function highlightsForFinding(
  finding: Finding,
  kind: PdfHighlight["kind"] = "selected",
): PdfHighlight[] {
  return finding.citations.flatMap((c) =>
    c.bboxes.map((box) => ({
      page: c.page,
      x0: box.x0,
      y0: box.y0,
      x1: box.x1,
      y1: box.y1,
      kind,
      findingId: finding.finding_id,
    })),
  );
}
```

---

## Testing Strategy

- **Backend API (`tests/test_api.py` via `pytest`):**
  - `GET /api/health` returns `200 OK`.
  - `POST /api/runs` with a synthetic PDF returns `run_id`, `findings`, `bundle`, `conversion_report`, and `pdf_url`; invalid non-PDF uploads return `400`.
  - `GET /api/runs/{run_id}/pdf` streams back the exact uploaded PDF bytes (`application/pdf`).
  - Unknown `run_id` returns `404`.
- **Frontend (`apps/viewer/src/__tests__/` via `vitest` + React Testing Library):**
  - `highlighting.test.ts`: clicking a finding or selecting substring text in the extracted pane resolves the exact `Citation.bboxes` and matching FHIR resource IDs (`d2f-<finding_id>` + its `Provenance`).
  - `search.test.ts`: searching text across PDF pages returns page-level matches and maps them to overlapping extracted findings and FHIR resources.
  - `App.test.tsx`: renders the 3-pane layout with mocked API response; verifies selecting a finding updates PDF highlight overlays and bottom FHIR pane; verifies search highlights matches in both panes.
- **Manual / Browser Verification:**
  - Start `uv run doc2fhir-api` and `npm run dev`, upload a synthetic chart from `scripts/make_chart.py`, verify side-by-side rendering, text selection → PDF highlight, search → bidirectional highlight, and bottom FHIR resource inspection.

---

## Boundaries

### Always
- Use 100% synthetic clinical PDFs only (zero real patient documents or PHI).
- Keep `doc2fhir_extract` and `doc2fhir_fhir` independent (`uv run lint-imports` must pass).
- Bind the local API server to `127.0.0.1` by default and store run sessions under git-ignored `out/`.
- Run both Python verification (`ruff`, `mypy`, `lint-imports`, `pytest`) and frontend verification (`npm run typecheck`, `npm test`, `npm run build`) before finishing.

### Ask first
- Adding `fastapi`, `uvicorn`, and `python-multipart` to `packages/api/pyproject.toml` (new Python dependencies).
- Adding any FHIR server write/load button in the UI (V1 is offline FHIR conversion only; never writes to shared HAPI at `localhost:8080`).
- Changing any existing `1.0.0` contract schema in `packages/contracts`.

### Never
- Touch `../CostReviewer` or copy code from it.
- Commit `node_modules/`, `apps/viewer/dist/`, or uploaded/generated PDFs under `out/`.
- Let the frontend or an LLM synthesize FHIR resources directly — FHIR resources shown in the bottom pane always come from `doc2fhir-fhir`'s deterministic `bundle.json`.

---

## Success Criteria

1. **API works end-to-end:** Uploading a synthetic PDF to `POST /api/runs` executes `doc2fhir` and returns valid `findings.json`, `bundle.json`, `conversion-report.json`, and a streamable PDF URL.
2. **Side-by-side view:** Opening `apps/viewer` displays the rendered PDF on the left and the page-synced extracted findings on the right, staying synchronized as the user navigates pages.
3. **Extracted selection → PDF highlight:** Clicking a finding or selecting text in the extracted pane highlights the exact normalized `BBox` coordinates on the corresponding PDF page (navigating to that page if needed) and shows the linked FHIR resource(s) in the bottom pane.
4. **PDF search → bidirectional highlight:** Searching any term in the search bar highlights matching text/regions in the PDF (with prev/next navigation) and highlights/filters the corresponding extracted findings and FHIR resources.
5. **Bottom FHIR inspector:** Displays the linked FHIR R4 resource(s) (`Observation`, `Condition`, `Provenance`, `DocumentReference`, `Patient`) with structured citation metadata (`meta.source`, `meta.tag`, `evidence-citation`) and raw JSON view.
6. **All checks pass:** Both Python gates (`ruff`, `mypy`, `lint-imports`, `pytest`) and frontend gates (`npm run typecheck`, `npm test`, `npm run build`) pass cleanly.

---

## Local laboratory review

- `GET /api/runs/{run_id}/review` returns reviewable laboratory findings, the extraction fingerprint and the latest decision revision.
- `PUT /api/runs/{run_id}/review/{finding_id}` accepts the current `findings_revision`, `revision`, `decision` (`accept` or `reject`) and a reason. Acceptance is restricted to eligible source-backed lab results. A stale revision returns `409`. The original findings remain the evidence record.
- `POST /api/runs/{run_id}/review/export` takes the same revision identifiers and returns the bundle and conversion report for that revision. The FHIR mapper excludes rejected and unresolved findings as usual. Timeline and summary continue to reflect the original extraction.
- Optional API bearer authentication covers the JSON API and the PDF URL. After a `401`, the viewer prompts for the existing operator token and keeps it in memory for the connection.

## Out of Scope (Deferred to V2)

- **Live HAPI FHIR server loading from the UI** — V1 uses offline `convert` only to avoid accidental writes to the shared HAPI server at `localhost:8080`.
- **Review for additional finding types and timeline recomputation from review** — the current pilot covers laboratory review and offline export.
- **Multi-user authentication and authorization** — the local single-user tool stores run metadata and decisions in SQLite and uses local session directories for documents and generated artifacts.
- **Scan-only identity verification** — optional OCR recovers image-only page findings for review. A native-text patient identifier is required for FHIR mapping.

---

### Approved Decisions
- **Python dependencies (`fastapi`, `uvicorn`, `python-multipart`):** Approved for `packages/api/pyproject.toml`.
- **Execution mode:** Always runs with LLM (`use_llm=True`); background job + 5-second UI polling with a "file will be available in a few minutes" status message.
- **Production hardening (auth, persistent queue, multi-user scaling):** Explicitly deferred to a future requirement.

## Open Questions

None — ready for planning.
