# Spec: Synthetic Chart Generator Prerequisite — V1

## Objective

Promote the synthetic clinical chart generator to a **prerequisite** (Roadmap step 3, ahead of OCR and benchmarking) so every extraction and FHIR conversion run can be driven by a deterministic, zero-PHI clinical PDF paired with a machine-readable **ground-truth answer key**.

Specifically, V1 will:
1. **Evolve `scripts/make_chart.py`** — keeping its existing clinical chart structure (EMS, ED, ICU vitals flowsheets, serial labs, microbiology, imaging, MAR, nursing/physician notes, consult, transfer summary, and deliberate edge cases) while adding CLI options (`--days`, `--seed`, `--output`, `--answer-key`) so it defaults to the current ~20-page 3-day sepsis admission and scales cleanly to configurable long admissions (e.g., 100+ pages).
2. **Formalize the Answer Key contract** — add versioned Pydantic models (`AnswerKeyDocument` and supporting types) to `packages/contracts` (`doc2fhir-contracts`), export `contracts/answer-key.schema.json`, and emit `<stem>.answer-key.json` alongside every generated PDF.
3. **Wire the generator into the extraction workflow** — add an end-to-end runner script (`scripts/run_pipeline.py`) that invokes the synthetic generator as a prerequisite step, passes the generated PDF directly into `doc2fhir-extract` (rules channel, with optional `--llm` pass-through), and optionally runs `doc2fhir-fhir convert` (or `load`).
4. **Update documentation** — reorder the Roadmap in `README.md` so the synthetic chart generator precedes OCR and benchmarking, and document the prerequisite workflow.

### Primary Users
- Developers and CI pipelines testing `doc2fhir-extract` and `doc2fhir-fhir` against deterministic, realistic clinical charts without real patient data.
- Upcoming OCR and Benchmark milestones (V2+), which will consume the generated PDFs and `answer-key.json` contract.

## Tech Stack

- **Language:** Python 3.11+ (managed via `uv` workspace)
- **PDF generation:** `reportlab>=4.2` (Apache-2.0 compatible, already in `dev` dependencies)
- **Contracts & validation:** `pydantic>=2` (already in `doc2fhir-contracts`), JSON Schema via `doc2fhir_contracts.schema`
- **Extraction & FHIR pipeline:** existing `doc2fhir-extract` and `doc2fhir-fhir` workspace packages (unchanged boundaries)
- **Quality & verification:** `pytest>=8.3`, `ruff>=0.8`, `mypy>=1.13` (`strict = true`), `import-linter>=2.1`

## Commands

```bash
# 1. Regenerate JSON Schemas after updating packages/contracts
uv run python -m doc2fhir_contracts.schema contracts

# 2. Generate a synthetic chart PDF + answer key (defaults: 3 days, seed 42, samples/chart_3day_sepsis.pdf)
uv run python scripts/make_chart.py
uv run python scripts/make_chart.py --days 14 --seed 42 -o samples/chart_14day_sepsis.pdf

# 3. Generate all sample PDFs (existing sample suite + default chart & answer key)
uv run python scripts/make_samples.py

# 4. End-to-end prerequisite runner: generate -> doc2fhir-extract (-> optional doc2fhir-fhir)
uv run python scripts/run_pipeline.py --days 3 --seed 42 --out-dir samples/run_default
uv run python scripts/run_pipeline.py --days 3 --seed 42 --out-dir samples/run_fhir --fhir-convert
uv run python scripts/run_pipeline.py --days 3 --seed 42 --out-dir samples/run_llm --llm --model medgemma2:e4b

# 5. Full verification gate (required before finishing any change)
uv run ruff check . && uv run ruff format --check . && uv run mypy packages tests && uv run lint-imports && uv run pytest
```

## Project Structure

```text
packages/contracts/src/doc2fhir_contracts/
  models.py               -> Add AnswerKeyDocument, AnswerKeyItem, AnswerKeyMetadata, EdgeCaseTag
  __init__.py             -> Export new answer-key contract symbols and ANSWER_KEY_SCHEMA_VERSION
  schema.py               -> Register "answer-key.schema.json": AnswerKeyDocument

contracts/
  answer-key.schema.json  -> Generated JSON Schema (checked in CI via tests/test_contracts.py)
  findings.schema.json    -> Existing (unchanged)
  conversion-report.schema.json -> Existing (unchanged)

scripts/
  make_chart.py           -> Parameterized synthetic chart generator (PDF + answer-key.json)
  make_samples.py         -> Updated to stay compatible with make_chart.py API
  run_pipeline.py         -> Prerequisite runner: generate chart -> doc2fhir-extract [-> doc2fhir-fhir]

tests/
  test_contracts.py       -> Schema drift check + validation tests for AnswerKeyDocument
  test_make_chart.py      -> Unit tests for determinism, --days scaling (3d & 100+ page), answer-key schema conformance, and page/quote grounding
  test_run_pipeline.py    -> Integration test: prerequisite generation -> doc2fhir-extract -> findings.json (and --fhir-convert)

README.md                 -> Reordered Roadmap (Synthetic generator before OCR) + usage snippet
```

## Code Style

All contract models follow the frozen, extra-forbid Pydantic pattern in `packages/contracts/src/doc2fhir_contracts/models.py`:

```python
ANSWER_KEY_SCHEMA_VERSION = "1.0.0"


class AnswerKeyItem(_Model):
    """One ground-truth clinical fact placed on a specific page of a synthetic PDF."""

    item_id: str
    kind: FindingKind
    label: str
    code: str | None = None
    value: float | int | str | None = None
    unit: str | None = None
    effective_time: str | None = None
    polarity: Polarity = Polarity.AFFIRMED
    experiencer: Experiencer = Experiencer.PATIENT
    certainty: Certainty = Certainty.CERTAIN
    expected_status: FindingStatus = FindingStatus.ACCEPTED
    page: int = Field(ge=1)
    quote: str
    edge_case: str | None = None  # e.g. "negation", "family_history", "hemolyzed_redraw", "unit_f_vs_c"
```

Key conventions:
- `from __future__ import annotations` in every module.
- Strict typing (`mypy --strict` passes across `packages/` and `tests/`).
- Ruff formatting and lint rules (`line-length = 110`, `E, F, I, B, UP, SIM`).
- Deterministic PDF output (`canvas.Canvas(..., invariant=1)`) and explicit `random.Random(seed)` instances (never mutating global `random` state).
- `extract` and `fhir` never import each other; scripts may invoke their public CLIs or Python entry points without breaking `import-linter`.

## Testing Strategy

- **Framework:** `pytest` (`uv run pytest`, offline by default — no live FHIR server or Ollama required).
- **Contract tests (`tests/test_contracts.py`):**
  - Verify `contracts/answer-key.schema.json` matches `doc2fhir_contracts.schema.render()` (no schema drift).
  - Validate round-trip JSON serialization and `extra="forbid"` rejection on `AnswerKeyDocument`.
- **Generator tests (`tests/test_make_chart.py`):**
  - Determinism: identical `--days` and `--seed` produce byte-identical PDFs and identical `answer-key.json` (excluding output file paths if any, or using relative/basename metadata).
  - Scaling: `--days 3` produces the baseline ~20+ page chart; a multi-day run (e.g., `--days 14` or `--days 18`) produces 100+ pages with valid `AnswerKeyDocument` output.
  - Self-consistency: every `AnswerKeyItem.quote` is verified to actually appear on `AnswerKeyItem.page` when read back with `pypdfium2` (so the answer key can never drift from the rendered PDF).
  - Deliberate edge cases: answer key explicitly tags negations, family history, past history, rule-out/uncertainty, hemolyzed potassium + redraw, held/discontinued meds, late-entry note, F vs C temperatures, and mixed date formats.
- **Pipeline prerequisite tests (`tests/test_run_pipeline.py`):**
  - Run `scripts/run_pipeline.py` into `tmp_path` (default rules-only mode and `--fhir-convert` mode) and assert that the generated PDF, `answer-key.json`, `findings.json`, and (when requested) `bundle.json` + `conversion-report.json` are all produced and validate against their respective contracts.

## Boundaries

### Always
- Use 100% synthetic patient data only (zero PHI, zero real documents).
- Keep `doc2fhir-contracts` free of imports from `doc2fhir-extract` and `doc2fhir-fhir`, and keep `extract` and `fhir` independent (`lint-imports`).
- Regenerate `contracts/*.schema.json` whenever `packages/contracts` changes.
- Verify every generated `AnswerKeyItem` quote against the actual rendered PDF page text in tests.
- Run the full verification command (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `pytest`) and report actual results.

### Ask first
- Adding any new third-party dependency to `pyproject.toml`.
- Changing existing fields in `FindingsDocument` or `ConversionReport` (breaking `1.0.0` contracts).
- Deleting or modifying any data on the shared HAPI FHIR server at `localhost:8080`.

### Never
- Touch `../CostReviewer` or copy code from it.
- Commit generated binary PDFs or `samples/` outputs to git.
- Add AGPL dependencies (license must remain Apache-2.0 compatible).
- Let an LLM write FHIR or fabricate answer-key facts outside the deterministic generator tables.

## Success Criteria

1. **Contract & Schema:** `AnswerKeyDocument` is defined in `doc2fhir-contracts` (`ANSWER_KEY_SCHEMA_VERSION = "1.0.0"`), exported from `doc2fhir_contracts`, and `contracts/answer-key.schema.json` is generated and verified in CI (`test_contracts.py`).
2. **Parameterized Generator:** `uv run python scripts/make_chart.py --days <N> --seed <S> -o <path.pdf>` deterministically writes `<path.pdf>` and `<path>.answer-key.json` (with SHA-256 of the PDF, page count, seed, days, patient metadata, and grounded `AnswerKeyItem` list).
3. **Baseline Preserved & Scalable to 100+ Pages:** Default `--days 3 --seed 42` preserves the 3-day sepsis ICU chart structure (~20+ pages) and all deliberate edge cases; increasing `--days` (e.g., `--days 15`) reliably generates a 100+ page chart with coherent multi-day vitals/labs/notes and a complete answer key.
4. **Answer-Key Grounding Guarantee:** 100% of `AnswerKeyItem` entries in the generated answer key have their `quote` present on the cited 1-based `page` when parsed back via `pypdfium2`.
5. **Prerequisite Pipeline Integration:** `uv run python scripts/run_pipeline.py ...` generates the synthetic PDF + answer key first, feeds the generated PDF into `doc2fhir-extract` to produce a valid `findings.json`, and (when `--fhir-convert` is passed) feeds `findings.json` into `doc2fhir-fhir convert` to produce a valid FHIR Bundle and `conversion-report.json`.
6. **Roadmap Updated:** `README.md` lists the synthetic chart generator as step 3 (prerequisite) ahead of OCR (step 4) and Benchmark (step 5).
7. **All Checks Green:** `uv run ruff check . && uv run ruff format --check . && uv run mypy packages tests && uv run lint-imports && uv run pytest` passes with zero errors.

## Out of Scope (Deferred)

- **Scan/fax rasterization & visual degradation** (skew, noise, low-DPI raster pages without a text layer) — deferred to V2 alongside the RapidOCR milestone (Roadmap step 4).
- **Benchmark scoring engine** (automated precision/recall, hallucination rate, F1, and latency comparison between `findings.json` and `answer-key.json`) — deferred to the Benchmark milestone (Roadmap step 5), which will consume the `AnswerKeyDocument` contract introduced here.
- **Multiple clinical archetypes** (e.g., outpatient chronic care, surgical, oncology templates) — deferred to V2; V1 scales the single-patient ICU sepsis trajectory across configurable days.
- **Live HAPI FHIR loading in automated tests** — `run_pipeline.py` may optionally pass through `--fhir-load --server ...`, but automated unit/integration tests stay offline (`-m 'not live'`).

## Open Questions

1. **Answer key coverage granularity:** Should `answer-key.json` record **every** lab/vital/diagnosis/med occurrence across all flowsheet and narrative pages, or only **distinct clinical events + every tagged edge case** (with exact page + quote)? Recording every occurrence in the structured tables + narrative edge cases gives exact recall/precision for the benchmark later, though a 100-page chart will have several hundred `AnswerKeyItem` entries — is that granularity what you want?
2. **Runner script invocation style:** Should `scripts/run_pipeline.py` call `doc2fhir_extract.pipeline.extract_document` / `doc2fhir_fhir` directly in-process (faster, typed) or shell out to `doc2fhir-extract` / `doc2fhir-fhir` CLIs via `subprocess` (tests exact CLI contract)?
