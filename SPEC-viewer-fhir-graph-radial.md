# Spec Delta: Patient-Centered FHIR Graph (No Provenance)

Status: implemented

## Objective

Update the interactive React Flow FHIR graph ([SPEC-viewer-fhir-graph.md](SPEC-viewer-fhir-graph.md)) so **Patient** is positioned at the center of the graph, all other FHIR resources (`Observation`, `Condition`, `DocumentReference`) radiate outward with edges originating from `Patient`, and `Provenance` resources are excluded from the graph view.

## Current Behavior

In [SPEC-viewer-fhir-graph.md](SPEC-viewer-fhir-graph.md):
- The graph uses a 4-column left-to-right layout (`DocumentReference` → `Provenance` → `Observation`/`Condition` → `Patient`) with `Patient` on the far right.
- Edges follow raw FHIR reference direction (`Observation` —`subject`→ `Patient`).
- `Provenance` nodes and edges are shown by default with a `Show Provenance` checkbox in the toolbar.

## New Behavior

1. **Patient-Centered Radial Layout (`apps/viewer/src/lib/fhirGraph.ts`):**
   - Place the `Patient` node at the center `(cx, cy)` of the canvas.
   - Arrange all linked resources (`Observation`, `Condition`, `DocumentReference`) radially around `Patient` (evenly spaced on a circle — or concentric rings when there are many nodes — so nodes never overlap).
   - Direct clinical relationship edges **outward from `Patient`**:
     - `Patient` —`observation`→ `Observation`
     - `Patient` —`condition`→ `Condition`
     - `Patient` —`document`→ `DocumentReference`
   - Keep `Observation` —`derivedFrom`→ `DocumentReference` and `Condition` —`evidence`→ `DocumentReference` secondary links (styled subtly) so source-document lineage remains visible without cluttering the hub-and-spoke layout.
2. **Exclude `Provenance` from Graph:**
   - Never render `Provenance` nodes or edges in the `Graph` tab (Provenance remains inspectable in the **Summary** and **Raw JSON** tabs).
   - Remove the `Show Provenance` checkbox from the `FhirGraph` toolbar.
3. **Preserve Existing Interactions:**
   - Smart default scope (`Full PDF` for small files, `Page N` for large files) and scope toggle remain unchanged.
   - Clicking any `Observation`, `Condition`, or `Patient` node still highlights its `Citation.bboxes` in `PdfPane` and syncs `ExtractedPane`.

## Success Criteria

1. `Patient` is placed at the geometric center of the graph and all `Observation`, `Condition`, and `DocumentReference` nodes are arranged radially around it with zero overlapping nodes.
2. Edges originate from `Patient` to each `Observation`, `Condition`, and `DocumentReference` node.
3. Zero `Provenance` nodes appear in the graph and no `Show Provenance` toggle is rendered in `FhirGraph`.
4. Unit tests in `apps/viewer/src/__tests__/fhirGraph.test.ts` and `App.test.tsx`, `npm run typecheck`, and `npm run build` all pass.

## Boundaries

- Inherits all boundaries from [SPEC-viewer.md](SPEC-viewer.md) and [SPEC-viewer-fhir-graph.md](SPEC-viewer-fhir-graph.md).
- Frontend-only change (`apps/viewer/src/lib/fhirGraph.ts`, `apps/viewer/src/components/FhirGraph.tsx`, and tests); no Python or FHIR Bundle changes.
