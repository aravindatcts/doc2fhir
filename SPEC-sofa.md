# Spec: Deterministic Daily SOFA Scoring Engine & Chart — V1

Status: implemented

## Objective

Build a **standalone, deterministic Sequential Organ Failure Assessment (SOFA) calculation engine** (`packages/sofa` / `doc2fhir-sofa`) aligned with established critical care clinical guidelines (Vincent et al., *Intensive Care Med* 1996; Sepsis-3 Consensus Definitions, Singer et al., *JAMA* 2016 — ESICM & SCCM), paired with a read-only FHIR R4 server client adapter, FastAPI endpoints in `doc2fhir-api`, and an interactive daily SOFA trajectory chart in `apps/viewer`.

### Why
Clinicians and clinical-data reviewers need to track daily multi-organ dysfunction trajectories and detect acute Sepsis-3 organ dysfunction ($\Delta\text{SOFA} \ge 2$) directly from structured FHIR R4 patient records without manual calculation or LLM arithmetic. Consistent with existing repository ADRs ([0001](docs/decisions/0001-citations-on-every-resource.md), [0002](docs/decisions/0002-llm-never-writes-fhir.md), [0003](docs/decisions/0003-flag-never-guess.md), [0005](docs/decisions/0005-shared-fhir-server.md)), **no LLM is ever involved in SOFA scoring**: every subscore is deterministically computed from coded FHIR resources, cites the exact FHIR resource(s) and source PDF page(s) that drove the score, and explicitly flags missing or unconvertible data rather than silently guessing.

### Primary Users & Workflows
1. **Standalone CLI / library consumer (`doc2fhir-sofa`):** Given a `patient_id` and FHIR R4 server base URL (or a local FHIR R4 Bundle JSON), pulls the patient's clinical resources read-only, computes per-day SOFA total and 6-organ subscores with full evidence traceability, and outputs deterministic JSON (`sofa-report.json`).
2. **Viewer clinician / reviewer (`apps/viewer`):** Opens a patient/run in the Timeline view and sees an interactive **Daily SOFA Score Chart** showing the daily total SOFA trajectory (`0–24`), Sepsis-3 $\Delta \ge 2$ alerts, missing-organ completeness indicators, and a click/hover **6-organ subscore breakdown** linking directly to the driving FHIR resources and PDF citations.

---

## Clinical Policy & Scoring Specification (Guideline Alignment)

### Authoritative Guidelines Supported in V1

Both established ESICM / SCCM guidelines are supported via an explicit `guideline` selector (`--guideline` CLI flag / `?guideline=` API query parameter):

1. **`sofa-1996-sepsis3` (Default):** Original SOFA (Vincent et al., *Intensive Care Med* 1996; 22:707–710) as operationalized by **Sepsis-3** (Singer et al., *JAMA* 2016; 315(8):801–810). Supports an optional `allow_spo2_fallback: bool` flag (default `False` under strict `sofa-1996-sepsis3`) that allows $\text{SpO}_2/\text{FiO}_2$ substitution when $\text{PaO}_2$ is absent (always flagged via `respiration_spo2_fallback_used`).
2. **`sofa-2-2025`:** Modernized **SOFA-2** (Ranzani, Singer, Salluh et al., *JAMA*, Oct 29, 2025 — ESICM & SCCM), incorporating $\text{SpO}_2/\text{FiO}_2$ alongside $\text{PaO}_2/\text{FiO}_2$, advanced ventilatory support (HFNC, NIV, CPAP/BiPAP, IMV, ECMO), norepinephrine + epinephrine dose summation, updated Hemostasis/Liver/Brain/Kidney thresholds, and RRT criteria.

### Profile 1: `sofa-1996-sepsis3` Thresholds (0–4 per organ; total 0–24)

For each calendar day (`YYYY-MM-DD`, wall-clock date as written per ADR 0003), each organ takes the **worst (highest-scoring)** qualifying measurement observed during that day:

| Organ System | Metric & Standard Codes (LOINC / RxNorm / SNOMED) | 0 | 1 | 2 | 3 | 4 |
|---|---|---|---|---|---|---|
| **Respiration** | $\text{PaO}_2/\text{FiO}_2$ (mmHg) — LOINC `50984-4` (direct ratio) or paired $\text{PaO}_2$ (`2703-7`, mmHg or kPa $\times 7.50062$) / $\text{FiO}_2$ (`3150-0` or `19994-3`, normalized to fraction `0.21–1.0`) within $\le 60\text{ min}$ + respiratory support flag (SNOMED mechanical ventilation / NIV procedure or observation) | $\ge 400$ | $< 400$ | $< 300$ | $< 200$ **with** respiratory support | $< 100$ **with** respiratory support |
| **Coagulation** | Platelets ($\times 10^3/\mu\text{L}$, UCUM `10*3/uL` or `10*9/L`) — LOINC `777-3`, `26515-7` | $\ge 150$ | $< 150$ | $< 100$ | $< 50$ | $< 20$ |
| **Liver** | Total Bilirubin — LOINC `1975-2` (`mg/dL`) or `14631-6` (`umol/L` $\div 17.104$) | $< 1.2\text{ mg/dL}$ ($< 20\text{ }\mu\text{mol/L}$) | $1.2\text{–}1.9$ ($20\text{–}32$) | $2.0\text{–}5.9$ ($33\text{–}101$) | $6.0\text{–}11.9$ ($102\text{–}204$) | $\ge 12.0$ ($\ge 205$) |
| **Cardiovascular** | MAP (LOINC `8478-0`, mmHg; or derived from paired SBP `8480-6` + DBP `8462-4` at same timestamp: $(\text{SBP} + 2\cdot\text{DBP})/3$, flagged as derived) **OR** Vasopressor/inotrope (`MedicationAdministration` with `status` in `completed`, `in-progress`, administered $\ge 1\text{ hr}$ when duration stated; doses in $\mu\text{g/kg/min}$): Dopamine (RxNorm `3628`), Dobutamine (`3616`), Epinephrine (`3992`), Norepinephrine (`7512`) | $\text{MAP} \ge 70$ | $\text{MAP} < 70$ | Dopamine $\le 5$ **or** Dobutamine (any dose) | Dopamine $> 5$ **or** Epinephrine $\le 0.1$ **or** Norepinephrine $\le 0.1$ | Dopamine $> 15$ **or** Epinephrine $> 0.1$ **or** Norepinephrine $> 0.1$ |
| **CNS** | Glasgow Coma Scale total (LOINC `9269-2`, integer `3–15`) | `15` | `13–14` | `10–12` | `6–9` | `< 6` (`3–5`) |
| **Renal** | Serum Creatinine — LOINC `2160-0` (`mg/dL`) or `14682-9` (`umol/L` $\div 88.42$) **OR** 24-hour Urine Output (LOINC `9192-6` / `3167-4`, `mL/day`) — higher subscore wins | $< 1.2\text{ mg/dL}$ ($< 110\text{ }\mu\text{mol/L}$) | $1.2\text{–}1.9$ ($110\text{–}170$) | $2.0\text{–}3.4$ ($171\text{–}299$) | $3.5\text{–}4.9$ ($300\text{–}440$) **or** UO $< 500\text{ mL/day}$ | $\ge 5.0$ ($\ge 441$) **or** UO $< 200\text{ mL/day}$ |

### Profile 2: `sofa-2-2025` Thresholds (Ranzani et al., *JAMA* Oct 2025; ESICM & SCCM)

| Organ System (Canonical Key) | Metric & Support Criteria | 0 | 1 | 2 | 3 | 4 |
|---|---|---|---|---|---|---|
| **Respiration** (`respiration`) | $\text{PaO}_2/\text{FiO}_2$ (mmHg) — **or** $\text{SpO}_2/\text{FiO}_2$ when $\text{PaO}_2$ unavailable and $\text{SpO}_2 < 97\%$ (room air $\text{FiO}_2 = 0.21$ flagged if unstated and $\text{SpO}_2$ recorded without supplemental $\text{O}_2$ support). Advanced support = HFNC, NIV/CPAP/BiPAP, IMV, or ECMO. | $\text{P/F} > 300$ ($\text{S/F} > 300$) | $\text{P/F} \le 300$ ($\text{S/F} \le 300$) | $\text{P/F} \le 225$ ($\text{S/F} \le 250$) — cap 2 without advanced support | $\text{P/F} \le 150$ ($\text{S/F} \le 200$) **with** advanced support | $\text{P/F} \le 75$ ($\text{S/F} \le 120$) **with** advanced support, **or** ECMO |
| **Hemostasis / Coagulation** (`coagulation`) | Platelets ($\times 10^3/\mu\text{L}$) | $> 150$ | $\le 150$ | $\le 100$ | $\le 80$ | $\le 50$ |
| **Liver** (`liver`) | Total Bilirubin (`mg/dL` / $\mu\text{mol/L}$) | $\le 1.2$ ($\le 20.6$) | $> 1.2\text{–}3.0$ ($\le 51.3$) | $> 3.0\text{–}6.0$ ($\le 102.6$) | $> 6.0\text{–}12.0$ ($\le 205$) | $> 12.0$ ($> 205$) |
| **Cardiovascular** (`cardiovascular`) | MAP (mmHg) **or** Vasopressor summation `NE + Epi` ($\mu\text{g/kg/min}$), Dopamine alone ($\mu\text{g/kg/min}$), Vasopressin/other vasopressor/inotrope, or Mechanical Circulatory Support (VA-ECMO/IABP/Impella) | $\text{MAP} \ge 70$ | $\text{MAP} < 70$ | `NE+Epi` $\le 0.2$, **or** Dopamine alone $\le 20$, **or** any other vasopressor/inotrope | `NE+Epi` $> 0.2\text{–}0.4$, **or** Dopamine alone $> 20\text{–}40$, **or** low-dose `NE+Epi` + other vasopressor/inotrope | `NE+Epi` $> 0.4$, **or** Dopamine alone $> 40$, **or** medium-dose `NE+Epi` + other vasopressor/inotrope, **or** MCS |
| **Brain / CNS** (`cns`) | Glasgow Coma Scale (`3–15`) **or** pharmacological delirium treatment | `15` (no delirium drug) | `13–14` **or** delirium drug | `9–12` | `6–8` | `3–5` |
| **Kidney / Renal** (`renal`) | Serum Creatinine (`mg/dL` / $\mu\text{mol/L}$), Urine Output, **or** active Renal Replacement Therapy (RRT) | $\le 1.2$ ($\le 110$) | $> 1.2\text{–}2.0$ ($\le 170$) | $> 2.0\text{–}3.5$ ($\le 300$) | $> 3.5$ ($> 300$) **or** UO $< 500\text{ mL/day}$ | Active RRT **or** UO $< 200\text{ mL/day}$ |

*(Note on $\text{SpO}_2/\text{FiO}_2$ ceiling & room-air rule: per JAMA 2025 Table 2 footnotes and ADR 0003, $\text{SpO}_2 \ge 97\%$ on the oxyhemoglobin plateau is flagged as `spo2_plateau_caveat`; when $\text{FiO}_2$ is not separately recorded, we NEVER silently assume $\text{FiO}_2 = 0.21$ unless explicitly enabled or documented as room air — otherwise record `status="insufficient_data"` with issue `fio2_not_documented` so clinicians see exact provenance. An explicit `assume_room_air_fio2: bool = False` option is available for synthetic charts without $\text{FiO}_2$ observations and always emits an informational issue `fio2_assumed_room_air`.)*

### Clinical Safety & Missing-Data Rules (ADR 0003: Flag, Never Guess)
1. **No silent zero-imputation without disclosure:** Following Sepsis-3/ESICM convention, `total_score` sums the measured organ subscores (unmeasured organs contribute `0`), **and every day also reports**:
   - `measured_domains: int` (`0..6`) and `missing_domains: list[OrganSystem]`
   - `min_possible_total: int` (`== total_score`) and `max_possible_total: int` (`total_score + 4 * len(missing_domains)`)
   - Per organ: `status: "measured" | "missing" | "insufficient_data"` and `score: int | None` (`None` when not measured).
2. **Respiratory support guard:** If $\text{PaO}_2/\text{FiO}_2 < 200$ without documented mechanical ventilation / positive-pressure respiratory support on that day, score is capped at `2` (per Vincent 1996 rule that scores 3–4 require respiratory support) and an issue `respiratory_support_not_documented` is recorded.
3. **Vasopressor dose & weight guard:** If norepinephrine/epinephrine/dopamine is documented in `mcg/min` (non-weight-based) and patient body weight (LOINC `29463-7`, `kg` or `[lb_av]`) is available, convert to `mcg/kg/min` and flag `vasopressor_weight_normalized`; if weight is missing or dose unit is unconvertible, record `status="insufficient_data"` with issue `vasopressor_dose_not_weight_based` and fall back to MAP if present (never guess a 70 kg weight).
4. **Sepsis-3 $\Delta\text{SOFA} \ge 2$:** Computed relative to baseline (first scored day's `total_score`, or `0` when `--baseline-zero` is selected per Sepsis-3 assumption of baseline 0 when no chronic dysfunction is known). Every alert carries `partial_data: bool` when `measured_domains < 6`.
5. **Excluded FHIR statuses:** Observations with `status` in `entered-in-error`, `cancelled`, `preliminary` (optional flag) and `MedicationAdministration` with `status` not in `completed`, `in-progress` are excluded and noted in `issues`.
6. **Non-diagnostic notice:** Every `SofaReport` includes a clinical transparency notice stating that SOFA is a descriptive severity score computed deterministically from available FHIR data and requires clinical review (especially on partial-data days).

---

## Tech Stack

- **Standalone Engine (`packages/sofa` / `doc2fhir-sofa`):** Python `>= 3.11`, Pydantic `>= 2.10,<3`, `doc2fhir-contracts`, `doc2fhir-fhir` (for read-only `FhirClient` / `FhirReaderPort` only — **zero** dependency on `doc2fhir-extract`, `doc2fhir-api`, `doc2fhir-bench`, or FastAPI).
- **Backend API (`packages/api` / `doc2fhir-api`):** FastAPI `>= 0.115`, Pydantic v2 response schemas exported to `contracts/openapi.json`, wired through `application/sofa_service.py` and `presentation/routes_sofa.py`.
- **Frontend UI (`apps/viewer`):** React 19, TypeScript (`strict: true`, `noUncheckedIndexedAccess: true`), Vite 6, Vitest + Testing Library. **Zero new runtime npm dependencies:** build the daily SOFA trajectory + stacked/expandable 6-organ chart as an accessible, responsive SVG component in `apps/viewer/src/features/sofa/` (matching the lightweight custom SVG pattern already established in `TrendTile.tsx` and `LanesPanel.tsx`).

---

## Commands

```sh
# Regenerate JSON schemas & OpenAPI contract
uv run python -m doc2fhir_contracts.schema contracts
uv run python -m doc2fhir_api.openapi contracts/openapi.json

# Python quality gates (lint, format, strict types, import boundaries, unit/integration tests)
uv run ruff check .
uv run ruff format --check .
uv run mypy packages tests
uv run lint-imports
uv run pytest -q
uv run pytest -m live -q   # optional: against running HAPI FHIR server at http://localhost:8080/fhir

# Standalone SOFA CLI (read-only FHIR server query or local bundle)
uv run doc2fhir-sofa --patient <patient-id> --server http://localhost:8080/fhir [-o sofa.json]
uv run doc2fhir-sofa --bundle <path/to/bundle.json> [-o sofa.json]

# Frontend quality gates
npm --prefix apps/viewer run check:arch
npm --prefix apps/viewer run typecheck
npm --prefix apps/viewer test
npm --prefix apps/viewer run build

# Local dev servers
uv run doc2fhir-api
npm --prefix apps/viewer run dev
```

---

## Project Structure

```text
packages/
  sofa/                                        # NEW standalone component (uv workspace member)
    pyproject.toml                             # name = "doc2fhir-sofa", depends on contracts + fhir
    src/doc2fhir_sofa/
      __init__.py
      models.py                                # Pydantic contracts: SofaReport, DailySofa, OrganScore, SofaEvidence, SofaIssue
      codes.py                                 # LOINC, RxNorm, SNOMED, UCUM code tables & exact unit converters
      scoring.py                               # Pure deterministic SOFA-1996/Sepsis-3 organ scorers & daily aggregator (zero I/O)
      fhir_extract.py                          # Pure FHIR R4 Bundle/Resource -> typed clinical observations/meds extractor
      fetcher.py                               # Read-only FHIR server fetcher using doc2fhir_fhir.client.FhirClient (GET only)
      cli.py                                   # Standalone CLI (`doc2fhir-sofa`)

packages/api/src/doc2fhir_api/
  application/sofa_service.py                  # Use case: pull patient FHIR resources (server + optional run bundle) -> SofaReport
  presentation/routes_sofa.py                  # GET /api/patients/{patient_id}/sofa & GET /api/runs/{run_id}/sofa

apps/viewer/src/
  features/sofa/
    api/sofaApi.ts                             # Typed validated HTTP calls via shared/api/http.ts
    hooks/useSofa.ts                           # Fetch + AbortController + refresh state
    components/
      SofaChartPanel.tsx                       # Interactive daily SOFA SVG trajectory chart (0-24) + Sepsis-3 markers
      SofaDayBreakdown.tsx                     # 6-organ subscore table (0-4 / N/A) with driving values & click-to-cite
  shared/api/validators.ts                     # Add parseSofaReport runtime validator

tests/
  test_sofa_scoring.py                         # Pure clinical boundary-value & unit-conversion tests (every 0/1/2/3/4 cutoff)
  test_sofa_fhir.py                            # FHIR resource parsing, paired PaO2/FiO2, vasopressors, read-only MockTransport
  test_sofa_api.py                             # FastAPI route tests, OpenAPI schema verification, error cases

apps/viewer/src/__tests__/
  SofaChartPanel.test.tsx                      # Rendering, day selection, missing-organ badges, Sepsis-3 alert, keyboard nav

contracts/
  sofa-report.schema.json                      # Generated JSON Schema for SofaReport
  openapi.json                                 # Updated OpenAPI spec including /sofa endpoints
```

---

## Code Style

- Follow [AGENTS.md](AGENTS.md) and existing workspace conventions (`ruff` line length 110, `mypy --strict`, zero `# type: ignore`, zero production `assert`, immutable Pydantic models with `ConfigDict(extra="forbid", frozen=True)`).
- Keep all clinical scoring functions pure, explicit, and table-driven:

```python
def score_platelets(value_10e3_per_ul: float) -> int:
    """SOFA Coagulation subscore (Vincent 1996 / Sepsis-3): platelets in 10^3/uL."""
    if value_10e3_per_ul >= 150.0:
        return 0
    if value_10e3_per_ul >= 100.0:
        return 1
    if value_10e3_per_ul >= 50.0:
        return 2
    if value_10e3_per_ul >= 20.0:
        return 3
    return 4
```

- Every boundary comparison must explicitly document inclusive vs. exclusive cutoffs (`< 400` vs `>= 400`, `< 1.2` vs `1.2–1.9`, etc.) and be backed by unit tests on exact boundary values (`150.0 -> 0`, `149.9 -> 1`, `100.0 -> 1`, `99.9 -> 2`, etc.).

---

## Testing Strategy

1. **Clinical Boundary & Guideline Verification (`tests/test_sofa_scoring.py`):**
   - Exhaustive boundary tests for every cutoff across all 6 organ systems (both SI and US units: `mg/dL` vs `umol/L` for creatinine & bilirubin; `mmHg` vs `kPa` for $\text{PaO}_2$; `%` vs fraction for $\text{FiO}_2$; `kg` vs `lb` for weight-normalized vasopressors).
   - Clinical edge cases: $\text{PaO}_2/\text{FiO}_2 < 200$ with vs. without respiratory support; multiple readings on the same day (worst score wins); creatinine vs. urine output (higher subscore wins); vasopressor `mcg/min` with vs. without patient weight; missing organs (`min_possible_total` vs `max_possible_total`); Sepsis-3 $\Delta \ge 2$ detection; excluded `entered-in-error` resources.
   - Multi-day synthetic sepsis progression fixture (e.g., Day 1 worsening septic shock $\to$ Day 2 peak vasopressor/AKI $\to$ Day 3 recovery) validating exact hand-calculated daily SOFA totals.
2. **FHIR Adapter & CLI Tests (`tests/test_sofa_fhir.py`):**
   - Offline `httpx.MockTransport` tests proving read-only `GET`-only FHIR server queries (never `POST`/`PUT`/`DELETE`), handling server unavailable (`status="unavailable"`), missing patient, and pairing $\text{PaO}_2$/$\text{FiO}_2$ within the 60-minute window.
   - CLI smoke test for `doc2fhir-sofa --bundle ...`.
3. **API & Contract Drift Tests (`tests/test_sofa_api.py`, `tests/test_contracts.py`):**
   - `GET /api/patients/{patient_id}/sofa` and `GET /api/runs/{run_id}/sofa` (including `?refresh=true` and `?source=server|combined`), 404/409 handling, and schema drift check for `contracts/sofa-report.schema.json` and `contracts/openapi.json`.
4. **Frontend UI & Accessibility Tests (`apps/viewer/src/__tests__/SofaChartPanel.test.tsx`):**
   - Renders daily SOFA line/area SVG chart, displays Sepsis-3 $\Delta \ge 2$ badge, distinguishes complete (`6/6`) vs. partial (`N/6`) days, supports clicking/keyboard-navigating days to inspect the 6-organ breakdown, and links evidence back to PDF/Timeline selection.
   - All existing checks (`check:arch`, `typecheck`, `vitest`, `vite build`, `lint-imports`) must remain green.

---

## Boundaries

- **Always:**
  - Keep `packages/sofa` an independent workspace package guarded by `import-linter` (`sofa` depends only on `doc2fhir_contracts` and `doc2fhir_fhir`; `extract`, `contracts`, and `fhir` must never import `sofa`).
  - Keep all FHIR server access **strictly read-only (`GET` only)** per ADR 0005.
  - Record exact driving FHIR resource IDs, timestamps, values, units, and source citations on every computed organ subscore.
  - Use synthetic data only; zero real patient data or PHI.
  - Run the full Python + frontend verification suites and regenerate `contracts/*.schema.json` + `contracts/openapi.json`.
- **Ask first:**
  - Installing any new Python or npm dependency (e.g., charting libraries like Recharts/Chart.js — V1 uses zero-dependency custom SVG).
  - Switching default guideline from classic SOFA-1996/Sepsis-3 to SOFA-2 (2025), or writing computed SOFA `Observation` resources back to the HAPI FHIR server.
  - Changing existing `/api/runs/*` or `/api/patients/*/timeline` response shapes.
- **Never:**
  - Use an LLM to calculate, estimate, or impute any SOFA subscore.
  - Silently fabricate missing clinical values (e.g., assuming 70 kg weight, assuming mechanical ventilation, or hiding that 3 of 6 organs were unmeasured).
  - Write, update, or delete data on the shared HAPI FHIR server at `http://localhost:8080/fhir`.
  - Touch `../CostReviewer`.

---

## Success Criteria

1. `packages/sofa` (`doc2fhir-sofa`) is an independent, `import-linter`-verified workspace package that computes deterministic daily SOFA scores (0–24) and 6-organ subscores (0–4 or `None`) from FHIR R4 resources (either pulled read-only from a FHIR server via `GET` or passed as a Bundle).
2. All 6 organ systems match Vincent (1996) / Sepsis-3 (Singer et al., *JAMA* 2016) cutoffs with 100% pass rate on boundary, unit-conversion, paired-$\text{PaO}_2/\text{FiO}_2$, vasopressor, and missing-data unit tests.
3. Every daily score transparently reports `measured_domains`, `missing_domains`, `min_possible_total`, `max_possible_total`, `delta_from_baseline`, `sepsis3_alert`, and per-organ driving FHIR resource evidence.
4. `GET /api/patients/{patient_id}/sofa` and `GET /api/runs/{run_id}/sofa` return validated `SofaReport` JSON covered by `contracts/openapi.json` and `contracts/sofa-report.schema.json`.
5. The Viewer UI renders an interactive, keyboard-accessible **Daily SOFA Score Chart** (with 0–24 daily trajectory, partial-data indicators, Sepsis-3 $\Delta \ge 2$ callouts, and interactive 6-organ subscore breakdown linked to PDF/Timeline citations) without adding bundle bloat or violating `check:arch`.
6. Full verification passes: `ruff check .`, `ruff format --check .`, `mypy packages tests`, `lint-imports`, `pytest`, `npm run check:arch`, `npm run typecheck`, `npm test`, and `npm run build`.

---

## Out of Scope (Deferred to V2)

- **qSOFA (Quick SOFA) bedside screening score** — deferred to V2; V1 focuses on full 6-organ daily SOFA.
- **Pediatric SOFA (pSOFA)** — deferred to V2 (requires age-adjusted MAP/creatinine cutoffs).
- **Rolling 24-hour sliding-window SOFA** — deferred to V2; V1 computes per calendar day (`YYYY-MM-DD`) aligned with `TimelineDay`.
- **Persisting computed SOFA scores back to HAPI as FHIR `Observation` / `RiskAssessment` resources** — deferred to V2 (preserves strict read-only FHIR server boundary in ADR 0005).
- **Extending `doc2fhir-extract` regex/LLM catalog for $\text{PaO}_2$, $\text{FiO}_2$, urine output, dopamine, epinephrine, dobutamine, vasopressin, and body weight** — deferred to a separate follow-up delta spec if synthetic PDF charts need to populate those fields directly (V1 engine reads them from any FHIR R4 server or bundle that contains them).

## Approved Decisions (Resolved 2026-12-08)

1. **Clinical guideline version:** Support **both** `sofa-1996-sepsis3` (default) and `sofa-2-2025` selectable via `--guideline` CLI flag / `?guideline=` API query param, plus an explicit `allow_spo2_fallback` / `assume_room_air_fio2` flag (always disclosed in `issues` per ADR 0003).
2. **Viewer data source scope:** Default to **Combined (Run Bundle + FHIR Server)** (`?source=combined`) with an explicit toggle to **FHIR Server only** (`?source=server`).
3. **Day windowing:** **Calendar day (`YYYY-MM-DD` wall-clock date as written)**, aligning 1:1 with `TimelineDay` in `apps/viewer`.
4. **Chart UI placement & library:** Render as a **collapsible top panel inside the Timeline view** using **zero-dependency custom SVG** (matching `TrendTile.tsx`). Clicking a day on the SOFA chart expands its 6-organ breakdown and links directly to the corresponding day / driving event in the Timeline and PDF panes.
5. **Baseline for Sepsis-3 $\Delta \ge 2$:** Default to **`first_day`** (`baseline_mode="first_day"`), with a toggle/parameter for **`zero`** (`baseline_mode="zero"`).
