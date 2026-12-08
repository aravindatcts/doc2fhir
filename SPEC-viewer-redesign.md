# Spec: Clinical Viewer UI Redesign — V1

Status: implemented

## Objective

Redesign the `doc2fhir` React viewer workspace (`apps/viewer`) to match the provided **Material-3 Light Clinical Surface** design across three cohesive, shell-consistent views paired with a sticky left **Source PDF** pane:

1. **Clinical Decision Workspace** — persistent patient context header (Sepsis-3 alert & FHIR sync status badges), elevated **Daily SOFA Score** card (trajectory chart + 6-organ breakdown table with clickable `FHIR · p.N` provenance chips), and **Key Clinical Signals** highlight cards linking directly to the PDF and Trends.
2. **Trends & Timeline** — document/patient scope switcher (`This document` / `All documents`), collapsible AI **Clinical Course** summary, 3-column **Historical Trends** sparkline cards with printed reference bands, **Clinical Course Lanes**, and filterable **Chronological Events** feed.
3. **FHIR R4 Data Explorer** — promoted from the current cramped bottom drawer into a dedicated full-height right-pane tab (with resource-count badge), featuring page/full-PDF scope toggle, a **light-mode Provenance Graph** (`@xyflow/react`) paired with a **Selected Resource Inspector Card**, a clean structured **Summary Table**, and a light-surface **Raw JSON** viewer.

### Why
- The current 3-pane layout stacks `FhirPane` as a ~280 px resizable bottom strip with a dark-mode graph canvas, cramping both the Timeline/SOFA pane and the FHIR Provenance Graph.
- Clinicians reviewing longitudinal charts want a unified 2-column split (sticky Source PDF on the left; focused task-specific workspace on the right) with crisp visual hierarchy, tabular monospace clinical values, high-contrast light-mode graph readability, and zero loss of existing functionality (PDF bbox highlighting, search navigation, laboratory review queue + offline export, AI clinical course summary, and deterministic daily SOFA-1/SOFA-2 scoring).

---

## Assumptions

1. **Frontend-only scope (`apps/viewer`):** No backend FastAPI endpoint changes, no database schema changes, and no writes to the shared HAPI FHIR server (ADR 0005 remains strictly read-only).
2. **Zero runtime CDN scripts & offline-first:** We will **not** embed `<script src="https://cdn.tailwindcss.com">` in `index.html`. Instead, we will implement the mockup's exact Material-3 color, spacing, radius, and typography tokens in native CSS custom properties (with local system font fallbacks if Google Fonts are unavailable offline) and crisp inline SVG icons — keeping zero new npm dependencies unless Tailwind build-time installation is explicitly approved (see Open Question 1).
3. **All existing features stay accessible:** Existing `ExtractedPane` findings list, `ReviewPanel` (approve/reject held labs + offline reviewed bundle export), `ClinicalCoursePanel` (AI summary), `SofaChartPanel` controls (SOFA-1/SOFA-2, Combined/FHIR Server, First day/Zero, Room-air FiO₂, SpO₂ fallback), `FhirGraph` (`@xyflow/react` lazy chunk), `Dashboard`, and Bearer `TokenForm` must continue working with zero regressions.
4. **Read-only FHIR actions:** The mockup buttons labeled `Sync Bundle` / `Approve & Sync to FHIR` will map to existing safe read-only / local-export actions (`Refresh FHIR` / `Export Reviewed FHIR Bundle`) rather than writing to the shared HAPI server (ADR 0005; see Open Question 3).
5. **Backward-compatible URL routing:** Existing `?run=<id>&view=timeline` deep links continue to work alongside new `?view=decision`, `?view=fhir`, and `?view=extracted` tabs.

---

## Tech Stack

- **Framework:** React 19 (`react`, `react-dom`), TypeScript 5.7 (strict mode, `noUncheckedIndexedAccess: true` in `tsconfig.app.json`), Vite 6
- **Graph & PDF:** `@xyflow/react` ^13.0.3 (lazy-loaded chunk, restyled to light clinical surface), `pdfjs-dist` ^4.10.38
- **Styling:** Native CSS custom properties (`src/styles/tokens.css` + modular feature CSS or updated `src/styles/app.css`) implementing the exact Material-3 light clinical palette, typography scale, spacing scale, and radii from the mockups — zero runtime CSS-in-JS or CDN scripts
- **Icons:** Lightweight, accessible inline SVG icon primitives (`src/shared/ui/Icons.tsx`, `aria-hidden="true"`) matching Material Symbols Outlined glyphs used in the mockups (zero external font-icon CDN dependency)
- **Testing:** Vitest 3, `@testing-library/react` 16, `@testing-library/jest-dom` 6, `jsdom` 26

---

## Commands

```bash
# Development server (proxies /api -> http://127.0.0.1:8000)
npm --prefix apps/viewer run dev

# Architecture boundary check (shared ->/ features, no cross-feature imports, fetch only in shared/api or api)
npm --prefix apps/viewer run check:arch

# Strict TypeScript check (production + test tsconfigs)
npm --prefix apps/viewer run typecheck

# Unit & component test suite
npm --prefix apps/viewer test

# Production build (must remain free of Vite chunk-size warnings)
npm --prefix apps/viewer run build
```

---

## Project Structure

```text
apps/viewer/
  index.html                                         # Optional font preload + page title
  scripts/check-boundaries.mjs                       # Enforced frontend architecture fitness check
  src/
    app/
      useUrlState.ts                                 # ?run=<id>&view=decision|timeline|fhir|extracted
    shared/
      ui/
        Icons.tsx                                    # Inline SVG icons (arrow_back, description, search, refresh, hub, list_alt, code, warning, check_circle, chevron_left/right, zoom_in/out)
      api/
        http.ts                                      # Existing AbortSignal + Bearer transport
        validators.ts                                # Existing runtime JSON validators
    styles/
      tokens.css                                     # Exact Material-3 light clinical palette, radii, spacing, typography tokens
      app.css                                        # Redesigned shell, cards, pill tabs, split layout, light-mode FHIR graph, SOFA & Trends styles
    pages/
      WorkspacePage.tsx                              # Unified 12-col split workspace (sticky 5-col PDF + 7-col tabbed clinical pane)
    components/
      TopBar.tsx                                     # Sticky shell header: Dashboard pill, brand+file chip, center segmented tabs, search, refresh icon button
      PdfPane.tsx                                    # Sticky 5-col Source PDF viewer with pill page/zoom controls and active extracted-count badge
      PatientHeaderCard.tsx                          # Persistent Patient Context header card (name, MRN, DOB, encounter span, Sepsis-3 & FHIR Synced badges)
      ExtractedPane.tsx                              # Restyled extracted findings & review panel (accessible via tab or drawer)
      TimelinePane.tsx                               # Redesigned Trends & Timeline tab (scope pill toggle, Clinical Course, 3-col Historical Trends, Lanes, Chronological Events)
      TrendTile.tsx                                  # Restyled Material-3 sparkline card with reference range band, status tone, and p.N badge
      LanesPanel.tsx                                 # Restyled Clinical Course Lanes card with date header and dot/bar tracks
      FhirPane.tsx                                   # Promoted full-height FHIR R4 Data Explorer (Header card, Page/Full scope toggle, Provenance Graph / Summary Table / Raw JSON + Selected Resource Inspector Card)
      FhirGraph.tsx                                  # Light-mode @xyflow/react Provenance Graph (#F1F3FE canvas, #0058BC DocumentReference, #E6F4EA Patient, #FFFFFF/#F1F3FE Observation nodes)
    features/
      sofa/
        components/
          SofaChartPanel.tsx                         # Elevated Daily SOFA Score card (Peak/Latest KPIs, polished SVG trajectory with whisker-safe score labels, compact controls)
          SofaDayBreakdown.tsx                       # Restyled Organ System Breakdown table with subscore pills and clickable FHIR · p.N provenance chips
      decision/
        components/
          ClinicalDecisionPane.tsx                   # Clinical Decision tab composing PatientHeaderCard, SofaChartPanel, and KeyClinicalSignalsRow
          KeyClinicalSignalsRow.tsx                  # 3-card biomarker highlight row (auto-selected from top abnormal/key lab series) with "View all N trends →" CTA
    __tests__/
      App.test.tsx                                   # Updated end-to-end workspace tab & cross-pane tests
      SofaChartPanel.test.tsx                        # SOFA card & whisker-safe label tests
      FhirExplorer.test.tsx                          # Dedicated FHIR R4 tab tests (Provenance Graph, Summary Table, Raw JSON, Resource Inspector, scope toggle)
      ClinicalDecisionPane.test.tsx                  # Clinical Decision tab tests (SOFA + Key Clinical Signals + jump-to-Trends + jump-to-PDF)
```

---

## Design System & Visual Specification

### Color Tokens (Light Mode — exact mockup values)
| Token | Value | Usage |
| :--- | :--- | :--- |
| `--surface` / `--bg` | `#F9F9FF` | App canvas background |
| `--surface-lowest` | `#FFFFFF` | Elevated cards, sticky header, active pill tab, PDF frame |
| `--surface-low` | `#F1F3FE` | Subtle inset containers (PDF canvas, chart box, graph box, table head) |
| `--surface-container` | `#ECEDF9` | Segmented tab tracks, file chip, neutral badges |
| `--surface-high` | `#E6E8F3` | Count badges inside tabs (`211`) |
| `--on-surface` | `#181C23` | Primary ink |
| `--on-surface-variant` | `#414755` | Secondary text, labels, axis ticks |
| `--outline-variant` | `#C1C6D7` | 1px card/table/header hairlines |
| `--primary` | `#0058BC` | Primary actions, active highlights, DocumentReference node, trajectory line |
| `--primary-hover` | `#0070EB` | Primary button hover (`light-primary-container`) |
| `--secondary-container` | `#A1BEFD` / `#2D4C83` | Secondary highlight pills (`Platelets · 98 K/uL`) |
| `--success` / `--success-container` | `#1B873F` / `#E6F4EA` (`#0D5325` ink) | Normal lab status, FHIR Synced badge, Patient graph node |
| `--warning` / `--warning-container` | `#B45309` / `#FEF3C7` (`#78350F` ink) | Low flags, SOFA subscore 2, Review Queue badge, partial-data pill |
| `--error` / `--error-container` | `#BA1A1A` / `#FFDAD6` (`#93000A` ink) | High/critical flags, Sepsis-3 Alert (`Δ ≥ 2`), SOFA subscore 3–4 |

### Typography, Radii & Spacing
- **Fonts:** UI/Headings `"Instrument Sans", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif`; Monospace clinical numbers/MRNs/IDs/pages `"Spline Sans Mono", ui-monospace, SFMono-Regular, Menlo, monospace` with `font-variant-numeric: tabular-nums`.
- **Type Scale:** `headline-lg` (`24px/30px 600`), `headline-md` (`18px/24px 600`), `title-md` (`15px/20px 600`), `body-md` (`14px/20px 400`), `body-sm` (`13px/18px 400`), `label-lg` (`13px/18px 600`), `label-sm` (`11px/14px 600`), `mono-sm` (`11px/16px 400`).
- **Radii:** Cards `16px` (`--radius-lg`), nested panels/sparkline tiles `12px` (`--radius-md`), inline highlights `6px` (`--radius-sm`), pill buttons/tabs/badges `9999px` (`--radius-full`).
- **Motion:** State transitions `120ms ease-out`; respect `prefers-reduced-motion: reduce`.

### Specific UX & Visual Improvements Included
1. **Promote `FHIR R4 Data` from bottom drawer to full-height right-pane tab:** Eliminates vertical cramping, shows the live FHIR resource count pill on the tab, displays `Page N` vs `Full PDF (N)` scope toggle, renders the `@xyflow/react` Provenance Graph in clean light mode (`#F1F3FE` canvas, `#0058BC` DocumentReference, `#E6F4EA` Patient, `#FFFFFF`/`#F1F3FE` Observation nodes), adds the **Selected Resource Inspector Card** below the graph, and upgrades **Summary** to a scannable structured table (`Resource`, `Coding & Value`, `Status`, `Page`).
2. **Fix SOFA partial-data whisker label overlap (from DevTools verification):** Add a white paint-order halo and offset partial-data score labels cleanly clear of upward dashed uncertainty whiskers.
3. **Fix form accessibility warning (from DevTools verification):** Ensure every `<input>`/`<select>` in the viewer has an explicit `id` and `name` attribute.

---

## Code Style

```tsx
// Example: Semantic token styling + strict TypeScript + accessible tablist pattern
export type WorkspaceView = "decision" | "timeline" | "fhir" | "extracted";

export function SegmentedTabList({
  active,
  fhirCount,
  onSelect,
}: {
  active: WorkspaceView;
  fhirCount: number;
  onSelect: (next: WorkspaceView) => void;
}) {
  return (
    <div role="tablist" aria-label="Workspace sections" className="seg-track">
      <button
        type="button"
        role="tab"
        aria-selected={active === "decision"}
        className={`seg-tab${active === "decision" ? " is-active" : ""}`}
        onClick={() => onSelect("decision")}
      >
        Clinical Decision
      </button>
      {/* ... */}
      <button
        type="button"
        role="tab"
        aria-selected={active === "fhir"}
        className={`seg-tab${active === "fhir" ? " is-active" : ""}`}
        onClick={() => onSelect("fhir")}
      >
        <span>FHIR R4 Data</span>
        <span className="seg-count tabular-nums">{fhirCount}</span>
      </button>
    </div>
  );
}
```

- **Conventions:** Strict TypeScript (`noUncheckedIndexedAccess: true`), no `any`, no direct `fetch()` outside `shared/api/` or `api/`, no cross-feature imports under `src/features/`, semantic HTML landmarks (`<header>`, `<main>`, `<section>`, `<article>`, `<table>`), keyboard-accessible `role="tablist"` (`ArrowLeft`/`ArrowRight`), and explicit `id`/`name` on all form controls.

---

## Testing Strategy

- **Unit & Component Tests (`vitest` + `@testing-library/react`):**
  - `ClinicalDecisionPane.test.tsx`: renders Patient Context header, Daily SOFA Score card, Organ Breakdown provenance click-to-PDF, and Key Clinical Signals cards with `"View all N trends →"` navigation.
  - `FhirExplorer.test.tsx`: verifies Page vs Full PDF scope toggle, Provenance Graph / Summary Table / Raw JSON tab switching, Selected Resource Inspector card updates on node/row selection, and click-to-PDF page jump.
  - `SofaChartPanel.test.tsx`, `TimelinePane.test.tsx`, `TimelineImprovements.test.tsx`, `App.test.tsx`, `ReviewPanel.test.tsx`: all existing assertions preserved or cleanly updated for the new tab navigation structure.
- **Static & Architecture Gates:** `npm --prefix apps/viewer run check:arch`, `npm --prefix apps/viewer run typecheck`, `npm --prefix apps/viewer run build` (zero chunk-size warnings).
- **Live Browser Verification (`/chrome-devtools`):** Visual + functional verification against `http://localhost:5173` on `chart_3day_sepsis.pdf` across all tabs (`Clinical Decision`, `Trends & Timeline`, `FHIR R4 Data`, and `Extracted & Review`), checking zero console/network errors, cross-pane PDF highlighting, and responsive layout.

---

## Boundaries

- **Always:**
  - Preserve 100% of existing clinical safety invariants (ADR 0001 citations, ADR 0002 zero LLM math, ADR 0003 flag never guess, ADR 0005 read-only HAPI FHIR server, ADR 0009 revisioned lab review & offline export).
  - Run `check:arch`, `typecheck`, `test`, and `build` after every task slice.
  - Maintain WCAG 2.1 AA contrast, keyboard navigation, and screen-reader labels.
- **Ask First:**
  - Installing Tailwind CSS or any new npm package (defaults to zero new dependencies via native CSS tokens).
  - Adding any backend API route that writes/syncs bundles to the shared HAPI FHIR server.
  - Redesigning the `Dashboard` landing page beyond token alignment.
- **Never:**
  - Load `https://cdn.tailwindcss.com` or any runtime CDN script into `apps/viewer`.
  - Drop or weaken existing tests, type checks, or `check-boundaries.mjs` rules.
  - Modify `packages/sofa`, `packages/api`, or `packages/extract` unless explicitly authorized in a separate spec.

---

## Success Criteria

1. Opening a completed run renders the unified **2-column sticky split workspace** (Left: Source PDF Viewer; Right: tabbed clinical workspace) with zero bottom FHIR drawer clutter.
2. Top bar renders the exact shell parity: `Dashboard` pill button, `doc2fhir` + filename pill, centered segmented tab control (`Clinical Decision`, `Trends & Timeline`, `FHIR R4 Data` with resource count pill, plus `Extracted & Review` per decision below), search box with match navigation, and refresh icon button.
3. **Clinical Decision** tab renders the Patient Context header, Daily SOFA Score card (with whisker-safe score labels and clickable `FHIR · p.N` provenance chips), and 3-card Key Clinical Signals row linking to PDF and Trends.
4. **Trends & Timeline** tab renders scope toggle (`This document` / `All documents`), Clinical Course summary, 3-column Historical Trends sparkline cards with printed reference bands, Clinical Course Lanes, and filterable Chronological Events feed.
5. **FHIR R4 Data** tab renders in full height with Page/Full-PDF scope toggle, light-mode `@xyflow/react` Provenance Graph + Selected Resource Inspector Card, structured Summary Table, and light-surface Raw JSON viewer.
6. Clicking any provenance chip, trend card, timeline event, or FHIR graph node highlights the corresponding text/bbox on the sticky Source PDF pane on the left.
7. All verification gates pass with zero errors and zero Vite chunk-size warnings: `check:arch`, `typecheck`, `vitest`, `vite build`, and live Chrome DevTools inspection.

---

## Out of Scope (Deferred to V2)

- **Dark mode toggle:** Design tokens include dark-mode reference colors, but V1 ships light clinical mode only; dark theme toggle is deferred to V2.
- **Write-back `Sync Bundle` / `Approve & Sync to FHIR` to HAPI server:** Requires explicit ADR 0005 revision, auth, and conflict-resolution design; V1 keeps FHIR server access read-only and uses existing local reviewed-bundle export.
- **Full Dashboard page redesign:** V1 focuses on the opened run Workspace (Dashboard inherits base palette tokens for visual coherence without structural rewrite).
- **Mobile bottom-sheet PDF switcher:** V1 uses responsive single-column stacking below `lg` (`1024px`); a dedicated mobile PDF drawer is deferred to V2.

---

## Open Questions

1. **Styling implementation (CSS tokens vs. build-time Tailwind):**
   - *Recommendation:* Implement the exact Material-3 tokens, layout, typography, and inline SVG icons in **native CSS (`tokens.css` + `app.css`) with zero new npm dependencies** and 100% offline support (optional Google Fonts `<link>` with clean system fallbacks).
   - *Alternative:* Install `tailwindcss` + `@tailwindcss/vite` as build-time devDependencies (never the CDN script).
2. **Where should `Extracted Findings & Review Queue` live?**
   - Currently `Extracted` holds the full findings list + `ReviewPanel` (approve/reject held labs + offline reviewed export). The mockups show 3 top tabs (`Clinical Decision`, `Trends & Timeline`, `FHIR R4 Data`), with a summary `Awaiting Clinical Review` card inside `Trends & Timeline`.
   - *Recommendation:* Either (a) add a compact **4th tab `Extracted & Review`** in the top segmented control (with held-count badge) so reviewers keep full access to `ExtractedPane` + `ReviewPanel` (and incomplete/processing runs land there automatically), OR (b) embed `ReviewPanel` + extracted findings list inside `Clinical Decision` / `Trends & Timeline`. Which do you prefer?
3. **Default tab when opening a completed run:**
   - *Recommendation:* Open completed runs directly on **`Clinical Decision`** (showing SOFA + Key Clinical Signals immediately), while uploading/processing/failed runs open on `Extracted & Review` (since timeline/SOFA require completion).
4. **Action buttons (`Sync Bundle` / `Approve & Sync to FHIR`) in the mockups:**
   - *Recommendation:* Keep ADR 0005 read-only safety — map the FHIR Explorer action button to **`Export Bundle (JSON)`** (or **`Refresh FHIR`**) and the Review Queue action to existing **`Export Reviewed FHIR`** offline download, rather than writing to HAPI. Confirm if you want strictly read-only/export for V1.
5. **External Google Fonts (`Instrument Sans`, `Spline Sans Mono`):**
   - *Recommendation:* Include non-blocking `<link>` in `index.html` with local system fallbacks (`-apple-system, BlinkMacSystemFont, sans-serif` and `ui-monospace, Menlo, monospace`) so it looks identical online and degrades gracefully offline. (Or keep 100% local system fonts with zero external requests?)
