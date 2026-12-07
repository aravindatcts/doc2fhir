# Implementation Plan: Side-by-Side PDF, Extraction & FHIR Viewer (V1)

Source spec: [SPEC-viewer.md](../SPEC-viewer.md)

## Overview

Build a local Python FastAPI server (`packages/api` → `doc2fhir-api`) and a React + TypeScript + Vite web application (`apps/viewer`) that let a reviewer upload a synthetic clinical PDF, run `doc2fhir` asynchronously with the LLM channel always enabled, poll every 5 seconds with a clear "file will be available in a few minutes" status message, and inspect the source PDF side-by-side with page-synced extracted findings, bidirectional text-selection/search highlighting, and a bottom FHIR R4 resource inspector.

## Dependency Graph

```text
Task 1: Local FastAPI backend (packages/api) with async background LLM job + status/PDF endpoints
    │
    ▼
Task 2: Scaffold apps/viewer (Vite + React + TS + contract types + API client + 5s polling upload flow)
    │
    ▼  [Checkpoint 1: Upload -> Async Job -> 5s Polling Flow Verified]
    │
    ├──► Task 3: PDF Viewer pane (pdfjs-dist canvas + zoom/page controls + BBox highlight overlay)
    │
    └──► Task 4: Extracted Information pane (page-synced findings + text/card selection -> PDF highlight)
            │
            ▼
         Task 5: Bidirectional PDF full-text search (search bar + PDF/extracted/FHIR highlight sync)
            │
            ▼
         Task 6: Bottom FHIR Resource Inspector (linked Observation/Condition/Provenance + Raw JSON)
            │
            ▼  [Checkpoint 2: Full 3-Pane Viewer + Verification Gates Green]
```

## Architecture Decisions

1. **Workspace isolation (`packages/api`):** `packages/api` sits above `doc2fhir` (`packages/cli`) and `doc2fhir-contracts`, calling `doc2fhir_cli.cli.run_pdf(..., use_llm=True)` so `doc2fhir_extract` and `doc2fhir_fhir` remain strictly independent (`lint-imports` contracts stay green).
2. **Non-blocking background job + 5-second polling:** Because MedGemma runs ~44 s/page on local Ollama, `POST /api/runs` writes the uploaded PDF to `out/viewer_sessions/<run_id>/`, registers an in-memory + disk-backed job state (`processing` → `completed` | `failed`), launches a background worker thread (injectable runner callable for fast offline `pytest` tests), and immediately returns `202 Accepted`. The UI polls `GET /api/runs/{run_id}` every 5 seconds using a clean `useEffect` interval with cleanup, showing *"File will be available in a few minutes..."* while processing.
3. **Normalized `[0, 1]` BBox overlay on `pdfjs-dist`:** `Citation.bboxes` are already normalized `[0, 1]` with top-left origin and page rotation applied (`doc2fhir_extract/pdf.py`). Rendering an absolutely positioned overlay layer sized identically to the rendered `pdfjs-dist` canvas lets us draw exact highlights (`left = x0 * 100%`, `top = y0 * 100%`, `width = (x1 - x0) * 100%`, `height = (y1 - y0) * 100%`) at any zoom level without coordinate drift.
4. **Pure highlighting & search modules (`src/lib/`):** Keep finding-to-bbox, text-selection-to-finding, PDF-text-to-finding search, and finding-to-FHIR-resource (`d2f-<finding_id>` + `Provenance` targeting it) mapping in pure TypeScript functions under `apps/viewer/src/lib/` so they are exhaustively unit-tested with Vitest without needing a real browser canvas.
5. **Offline FHIR conversion only (V1):** The API runs `load=False` (offline `convert`) so V1 never writes to the shared HAPI server at `localhost:8080`.

## Task List

Detailed tasks, acceptance criteria, and verification steps are tracked in [tasks/todo-viewer.md](todo-viewer.md).

### Phase 1: Backend API & Frontend Polling Shell
- [ ] Task 1: Implement `packages/api` FastAPI server with async LLM job runner and pytest suite
- [ ] Task 2: Scaffold `apps/viewer` with contract types, API client, and PDF upload + 5-second polling UI

### Checkpoint 1: Foundation
- [ ] Backend `pytest tests/test_api.py`, `ruff`, `mypy`, `lint-imports` pass
- [ ] Frontend `npm run typecheck`, `npm test`, `npm run build` pass
- [ ] Uploading a PDF triggers `202 Accepted`, polls every 5 s with status message, and transitions to loaded state on completion

### Phase 2: Side-by-Side Viewer, Highlighting & Search
- [ ] Task 3: Build `PdfPane` (`pdfjs-dist` canvas rendering, page/zoom controls, normalized BBox highlight overlay)
- [ ] Task 4: Build `ExtractedPane` (page-synced findings list, clicking/selecting text highlights exact PDF `Citation.bboxes`)
- [ ] Task 5: Build bidirectional PDF search (`src/lib/search.ts` + `TopBar` search with prev/next match & dual-pane highlights)

### Phase 3: Bottom FHIR Inspector & End-to-End Verification
- [ ] Task 6: Build `FhirPane` bottom drawer (linked FHIR resources summary + citation metadata + Raw JSON tab) and wire full 3-pane `App.tsx`

### Checkpoint 2: Complete
- [ ] All Python gates (`ruff check`, `ruff format --check`, `mypy packages tests`, `lint-imports`, `pytest`) pass
- [ ] All frontend gates (`npm run typecheck`, `npm run lint`, `npm test`, `npm run build`) pass
- [ ] Manual browser check with a synthetic PDF confirms side-by-side sync, text-selection highlight, PDF search, and bottom FHIR view

## Parallelization Opportunities

- Tasks 1 → 2 are sequential (Task 2's API client matches Task 1's response contract).
- Once Task 2 is complete, Tasks 3 (`PdfPane`), 4 (`ExtractedPane`), and 6 (`FhirPane`) can be developed in parallel against the shared `src/types/contracts.ts` and `src/lib/highlighting.ts` interfaces, then integrated with Task 5 (Search) in `App.tsx`.

## Risks and Mitigations

| Risk | Impact | Mitigation |
|------|--------|------------|
| `pdfjs-dist` worker bundling issues in Vite dev/prod builds | Med | Configure `GlobalWorkerOptions.workerSrc` via Vite `?url` import (`pdfjs-dist/build/pdf.worker.min.mjs?url`) and verify with `npm run build`. |
| LLM job runs several minutes on multi-page PDFs (browser/proxy timeout) | High | `POST /api/runs` returns `202 Accepted` immediately; background thread executes `run_pdf(..., use_llm=True)`; UI polls `GET /api/runs/{run_id}` every 5 s. |
| Selecting partial text in `ExtractedPane` doesn't map cleanly to a finding | Med | Attach `data-finding-id` on each finding container and match `window.getSelection()` both by ancestor `data-finding-id` and by substring match against page finding quotes/labels in `src/lib/highlighting.ts`. |
| PDF search hits text that has no corresponding extracted finding (e.g. narrative prose) | Low | Highlight PDF text-layer match in `PdfPane` regardless; highlight/filter overlapping findings in `ExtractedPane` whenever a match overlaps a finding's page + quote. |
| Large `apps/viewer/node_modules` or session PDFs accidentally committed | Low | Add `apps/viewer/node_modules/`, `apps/viewer/dist/`, and `out/` (already ignored) to `.gitignore`. |

## Open Questions

None — all requirements and dependencies are confirmed in [SPEC-viewer.md](../SPEC-viewer.md).
