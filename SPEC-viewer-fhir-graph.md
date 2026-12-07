# Spec Delta: Resizable Bottom FHIR Pane & Interactive FHIR Resource Graph

Status: implemented

## Objective

Enhance the bottom FHIR Resource Inspector in `apps/viewer` with two capabilities:
1. **Adjustable (drag-to-resize) bottom pane** so reviewers can smoothly resize the bottom FHIR panel vertically between a compact strip and a large inspection workspace.
2. **Interactive FHIR Resource Relationship Graph** (new **Graph** tab alongside **Summary** and **Raw JSON**) visualizing how every FHIR R4 resource generated for the uploaded PDF is interlinked (`Patient`, `DocumentReference`, `Observation`, `Condition`, and `Provenance`), with click-to-inspect and bidirectional highlighting back to the PDF and Extracted panes.

## Current Behavior

In [SPEC-viewer.md](SPEC-viewer.md) (V1):
- The bottom `FhirPane` has a fixed `240px` height with only a binary collapse/expand toggle (`▲` / `▼`).
- `FhirPane` offers two tabs (**Summary** and **Raw JSON**) showing only the resources for the active finding/page as flat pills, with no visualization of the reference graph across the PDF's FHIR Bundle.

## New Behavior

### 1. Drag-to-Resize Bottom Pane
- Add a horizontal drag handle (`row-resize` cursor, keyboard-accessible via `ArrowUp`/`ArrowDown` with `role="separator"`) along the top edge of `FhirPane`.
- Dragging adjusts the bottom pane height smoothly between `140px` and `70vh` (default `260px`) while the top split workspace (`PdfPane` + `ExtractedPane`) flexes cleanly without clipping or scroll lock.
- Collapse/expand toggle still works and remembers the last dragged height when re-expanded.

### 2. FHIR Resource Relationship Graph (`Graph` Tab)
- **Deterministic graph extraction (`apps/viewer/src/lib/fhirGraph.ts`):**
  - Parses all resources from `bundle.json` (no backend changes required — all references are already in the FHIR Bundle).
  - Creates typed nodes grouped by `resourceType` (`Patient`, `DocumentReference`, `Observation`, `Condition`, `Provenance`), carrying label, status/code summary, `findingId` (if applicable), and cited `page`.
  - Extracts directed labeled edges from standard FHIR references:
    - `Observation` / `Condition` / `DocumentReference` —`subject`→ `Patient`
    - `Observation` —`derivedFrom`→ `DocumentReference`
    - `Condition` —`evidence.detail`→ `DocumentReference`
    - `Provenance` —`target`→ `Observation` | `Condition` | `Patient` | `DocumentReference`
    - `Provenance` —`entity.what`→ `DocumentReference`
- **Interactive React Flow Graph (`@xyflow/react` in `apps/viewer/src/components/FhirGraph.tsx`):**
  - Deterministic layered layout organized left-to-right by role:
    `DocumentReference` → `Provenance` → `Observation` / `Condition` → `Patient`
  - Built with `@xyflow/react` (`ReactFlow`, `Background`, `Controls`, `MiniMap`, labeled directed edges, draggable nodes, pan/zoom, fitView).
  - **Smart default scope toggle:**
    - **Small PDF** (`page_count <= 5` and non-Provenance resources `<= 40`): defaults to **Full PDF Bundle** (entire document graph).
    - **Large PDF** (`page_count > 5` or non-Provenance resources `> 40`): defaults to **Active Page** (so 100+ page charts stay fast and readable), with a one-click toggle between **Active Page** and **Full PDF Bundle** plus a **Show Provenance** toggle.
  - **Bidirectional interactivity:**
    - Clicking any `Observation` or `Condition` node selects that finding → highlights its `Citation.bboxes` in `PdfPane` (jumping to its page), highlights its card in `ExtractedPane`, and shows its details.
    - Clicking the `Patient` node highlights patient citations in `PdfPane`.
    - Clicking any node also highlights its directly connected edges and neighbor nodes, with a quick button to inspect its **Summary** or **Raw JSON**.

## Success Criteria

1. **Resizable bottom pane:** Dragging the top divider of `FhirPane` resizes it smoothly between `140px` and `70vh`; collapsing and expanding restores the previous height; `PdfPane` and `ExtractedPane` remain usable at all heights.
2. **Complete reference graph extraction:** `buildFhirGraph(bundle)` accurately extracts all nodes and directed edges (`subject`, `derivedFrom`, `evidence.detail`, `target`, `entity.what`) for a multi-resource `bundle.json`, verified by unit tests in `src/__tests__/fhirGraph.test.ts`.
3. **Interactive graph tab:** Switching to the **Graph** tab renders the layered SVG graph with distinct colors per `resourceType`, supports **Page / Selection** vs **Full PDF** scope and `Provenance` visibility toggle, and clicking an `Observation`/`Condition` node highlights its exact `Citation.bboxes` in `PdfPane`.
4. **No regressions:** Existing **Summary** and **Raw JSON** tabs, 5-second polling, text-selection highlighting, and PDF search continue to pass all checks (`tsc --noEmit`, `vitest run`, `vite build`, plus Python gates).

## Boundaries

- **Always:** Keep graph construction pure and deterministic in `src/lib/fhirGraph.ts` with Vitest coverage; preserve `doc2fhir_extract` / `doc2fhir_fhir` independence (no Python backend changes needed).
- **Ask first:** Adding any third-party graph library (e.g. `reactflow` / `cytoscape`) — V1 delta proposes a zero-dependency interactive SVG graph with pan/zoom so the bundle stays lean and fast.
- **Never:** Invent FHIR links not present in `bundle.json`.

## Out of Scope (Deferred)

- **Force-directed physics simulation / manual node dragging** — deferred to V2; V1 uses a clean deterministic layered layout with pan/zoom.
- **Exporting the graph as PNG/SVG** — deferred to V2.

## Approved Decisions

- **Graph library:** `@xyflow/react` (React Flow) approved.
- **Default scope:** Full PDF Bundle for small files (`<= 5` pages and `<= 40` non-Provenance resources); Active Page for large files, with manual toggle between both.
