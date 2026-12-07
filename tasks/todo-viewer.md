# Task List: Side-by-Side PDF, Extraction & FHIR Viewer (V1)

Source plan: [tasks/plan-viewer.md](plan-viewer.md) | Source spec: [SPEC-viewer.md](../SPEC-viewer.md)

---

## Task 1: Implement `packages/api` FastAPI server with async LLM job runner

**Description:** Create the `packages/api` workspace package (`doc2fhir-api`) exposing `GET /api/health`, `POST /api/runs` (accepts a PDF upload, saves it under `out/viewer_sessions/<run_id>/`, starts a background job running `doc2fhir_cli.cli.run_pdf(..., use_llm=True, load=False)`, and immediately returns `202 Accepted`), `GET /api/runs/{run_id}` (returns `status: processing | completed | failed`, status message, and parsed `findings`, `bundle`, `conversion_report`, `pdf_url` once completed), and `GET /api/runs/{run_id}/pdf` (streams the uploaded PDF). Wire `doc2fhir-api` into root `pyproject.toml` and add FastAPI `TestClient` tests using an injectable fast runner stub.

**Acceptance criteria:**
- [ ] `POST /api/runs` validates PDF uploads (rejecting non-PDFs with `400` and oversized > 50 MB with `413`), spawns background execution with `use_llm=True`, and returns `202 Accepted` with `{run_id, status: "processing", message}`.
- [ ] `GET /api/runs/{run_id}` returns `processing` while running, `completed` with `findings`, `bundle`, `conversion_report`, and `pdf_url` when done, `failed` with error detail on exception, and `404` for unknown IDs.
- [ ] `GET /api/runs/{run_id}/pdf` returns `application/pdf` matching the uploaded bytes.
- [ ] `uv run lint-imports` passes (`doc2fhir_extract` and `doc2fhir_fhir` remain independent).

**Verification:**
- [ ] Tests pass: `uv run pytest tests/test_api.py`
- [ ] Lint/types pass: `uv run ruff check . && uv run mypy packages tests && uv run lint-imports`
- [ ] Manual check: `uv run doc2fhir-api --help` prints CLI options

**Dependencies:** None

**Files likely touched:**
- `packages/api/pyproject.toml`
- `packages/api/src/doc2fhir_api/__init__.py`
- `packages/api/src/doc2fhir_api/app.py`
- `packages/api/src/doc2fhir_api/cli.py`
- `pyproject.toml`
- `tests/test_api.py`

**Estimated scope:** Medium (5–6 files)

---

## Task 2: Scaffold `apps/viewer` with contract types, API client, and 5-second polling upload flow

**Description:** Initialize the React 19 + TypeScript + Vite + Vitest project in `apps/viewer/` with `/api` proxy to `127.0.0.1:8000`, TypeScript contract interfaces matching `findings.json`, `bundle.json`, and `conversion-report.json`, an API client (`uploadPdf`, `fetchRun`, `pdfUrl`), and the top bar upload flow that polls `GET /api/runs/{run_id}` every 5 seconds while displaying *"File will be available in a few minutes..."*. Update `.gitignore` for `apps/viewer/node_modules/` and `apps/viewer/dist/`.

**Acceptance criteria:**
- [ ] `apps/viewer` builds cleanly (`npm run build`) and passes `npm run typecheck` with `strict: true`.
- [ ] Uploading a PDF triggers `POST /api/runs` and starts a 5-second polling interval (`5000 ms`) displaying the waiting message until `status === "completed"` or `"failed"`, cleaning up timers on unmount or new upload.
- [ ] Unit tests verify the 5-second polling lifecycle (`processing` → `completed` and `processing` → `failed`) using fake timers.

**Verification:**
- [ ] Tests pass: `cd apps/viewer && npm test`
- [ ] Build succeeds: `cd apps/viewer && npm run typecheck && npm run build`

**Dependencies:** Task 1

**Files likely touched:**
- `apps/viewer/package.json`
- `apps/viewer/tsconfig.json`
- `apps/viewer/vite.config.ts`
- `apps/viewer/src/types/contracts.ts`
- `apps/viewer/src/api/client.ts`
- `.gitignore`

**Estimated scope:** Medium (5–6 files)

---

## Checkpoint 1: Foundation (After Tasks 1–2)
- [ ] `uv run pytest tests/test_api.py` and `uv run lint-imports` pass
- [ ] `cd apps/viewer && npm run typecheck && npm test && npm run build` pass
- [ ] Upload → `202 Accepted` → 5-second polling → completed state works end-to-end

---

## Task 3: Build `PdfPane` with `pdfjs-dist` canvas rendering and normalized BBox highlight overlay

**Description:** Implement `apps/viewer/src/components/PdfPane.tsx` and `apps/viewer/src/lib/highlighting.ts` to render the uploaded PDF via `pdfjs-dist`, expose page navigation (prev/next/jump-to-page) and zoom controls, extract per-page text items for search, and render normalized `[0, 1]` bounding-box overlays (`selected` vs `search` styles) aligned to the rendered canvas.

**Acceptance criteria:**
- [ ] `PdfPane` renders any 1-based page from `pdfUrl` with working prev/next page and zoom controls.
- [ ] Normalized `Citation.bboxes` render as accurately positioned highlight rectangles over the PDF canvas at any zoom level.
- [ ] `highlightsForFinding()` and text-selection highlight helpers have unit tests in `src/__tests__/highlighting.test.ts`.

**Verification:**
- [ ] Tests pass: `cd apps/viewer && npm test`
- [ ] Build succeeds: `cd apps/viewer && npm run typecheck && npm run build`

**Dependencies:** Task 2

**Files likely touched:**
- `apps/viewer/src/lib/highlighting.ts`
- `apps/viewer/src/components/PdfPane.tsx`
- `apps/viewer/src/__tests__/highlighting.test.ts`

**Estimated scope:** Medium (3 files)

---

## Task 4: Build `ExtractedPane` with page-synced findings and text-selection → PDF highlighting

**Description:** Implement `apps/viewer/src/components/ExtractedPane.tsx` to display extracted findings synchronized to the currently viewed PDF page (with an optional "All pages" toggle and status/channel/reconciliation badges). Clicking a finding card OR highlighting/selecting text inside the extracted pane resolves the matching finding(s) and notifies `App` to highlight their `Citation.bboxes` on `PdfPane` (navigating to the cited page if needed).

**Acceptance criteria:**
- [ ] Navigating PDF pages updates `ExtractedPane` to show findings for the active page (plus page-level issues/warnings).
- [ ] Clicking a finding highlights its `Citation.bboxes` in `PdfPane`.
- [ ] Selecting text (`onMouseUp` / `window.getSelection()`) inside `ExtractedPane` resolves the containing or matching finding and highlights the corresponding region in `PdfPane`.

**Verification:**
- [ ] Tests pass: `cd apps/viewer && npm test`
- [ ] Build succeeds: `cd apps/viewer && npm run typecheck && npm run build`

**Dependencies:** Task 3

**Files likely touched:**
- `apps/viewer/src/components/ExtractedPane.tsx`
- `apps/viewer/src/lib/highlighting.ts`
- `apps/viewer/src/__tests__/highlighting.test.ts`

**Estimated scope:** Small (2–3 files)

---

## Task 5: Build bidirectional PDF full-text search

**Description:** Implement `apps/viewer/src/lib/search.ts` and the search controls in `apps/viewer/src/components/TopBar.tsx`. Searching any term queries across all PDF page text items (extracted by `pdfjs-dist`) and extracted findings, highlights all matching regions in `PdfPane` with prev/next match navigation (auto-jumping pages), and highlights/filters the corresponding extracted findings in `ExtractedPane` and linked FHIR resources in `FhirPane`.

**Acceptance criteria:**
- [ ] Searching any string returns ordered cross-page matches with match count (`e.g. 2 / 7`) and prev/next navigation.
- [ ] Active search matches highlight in `PdfPane` and simultaneously highlight matching findings in `ExtractedPane`.
- [ ] Clearing the search restores normal page-synced view cleanly.

**Verification:**
- [ ] Tests pass: `cd apps/viewer && npm test`
- [ ] Build succeeds: `cd apps/viewer && npm run typecheck && npm run build`

**Dependencies:** Tasks 3, 4

**Files likely touched:**
- `apps/viewer/src/lib/search.ts`
- `apps/viewer/src/components/TopBar.tsx`
- `apps/viewer/src/__tests__/search.test.ts`

**Estimated scope:** Medium (3 files)

---

## Task 6: Build bottom `FhirPane` inspector and assemble full 3-pane `App.tsx`

**Description:** Implement `apps/viewer/src/components/FhirPane.tsx` as a collapsible bottom panel that displays the FHIR R4 resources (`Observation`, `Condition`, `Provenance`, `DocumentReference`, `Patient`) from `bundle.json` linked to the currently selected finding (`d2f-<finding_id>` + its `Provenance`), active page, or search hit. Provide both a structured summary view (`resourceType`, `id`, code, value/unit, `meta.source`, `meta.tag`, `evidence-citation`) and a raw JSON view. Wire all three panes (`PdfPane`, `ExtractedPane`, `FhirPane`, `TopBar`) together in `App.tsx` with component integration tests in `App.test.tsx`.

**Acceptance criteria:**
- [ ] Selecting a finding in `ExtractedPane` displays its exact FHIR resource (`Observation`/`Condition`) and linked `Provenance` in `FhirPane`.
- [ ] Structured summary shows `meta.source`, `meta.tag`, and `evidence-citation` values; Raw JSON tab shows the exact resource JSON from `bundle.json`.
- [ ] Full 3-pane layout renders cleanly and passes component tests in `App.test.tsx`.

**Verification:**
- [ ] Frontend tests & build: `cd apps/viewer && npm run typecheck && npm run lint && npm test && npm run build`
- [ ] Python verification gate: `uv run ruff check . && uv run ruff format --check . && uv run mypy packages tests && uv run lint-imports && uv run pytest`
- [ ] Manual browser check: start `uv run doc2fhir-api` + `cd apps/viewer && npm run dev`, upload a synthetic PDF from `scripts/make_chart.py`, confirm polling message, side-by-side rendering, text-selection highlight, PDF search, and bottom FHIR view.

**Dependencies:** Tasks 3, 4, 5

**Files likely touched:**
- `apps/viewer/src/components/FhirPane.tsx`
- `apps/viewer/src/App.tsx`
- `apps/viewer/src/styles/app.css`
- `apps/viewer/src/__tests__/App.test.tsx`

**Estimated scope:** Medium (4 files)

---

## Checkpoint 2: Complete (After Task 6)
- [ ] All Python checks green (`ruff`, `mypy`, `lint-imports`, `pytest`)
- [ ] All frontend checks green (`typecheck`, `lint`, `vitest`, `vite build`)
- [ ] Manual browser walkthrough confirms all 6 Success Criteria in [SPEC-viewer.md](../SPEC-viewer.md)
- [ ] Ready for human review
