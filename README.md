# doc2fhir

Turn clinical PDFs into FHIR R4 resources where **every resource is traceable to the exact words on the page**,
and every problem is flagged rather than guessed or silently dropped.

> Status: v0.1, early. Rules channel, optional MedGemma/LangExtract channel, and the deterministic synthetic
> chart generator (with paired `answer-key.json`) exist. OCR for scanned pages and benchmarking are next
> (see Roadmap).
> Synthetic data only. Not for clinical use.

## How it works

```
PDF ──► doc2fhir-extract ──► findings.json ──► doc2fhir-fhir ──► FHIR Bundle ──► FHIR server
        words + positions     findings with      deterministic     citations on     validate, hold back
        rules + MedGemma      citations          mapper            every resource   failures, report
```

1. **Read:** pypdfium2 gives the page text and a box for every character. Words keep their character
   offsets and their box on the page (0–1, top-left origin, page rotation applied).
2. **Extract:** the rules channel finds labs, vitals, blood pressure, MAR administrations, procedure-note
   headings, encounter events (arrival, admission, transfer), diagnoses (with negation, family history,
   "history of" and uncertainty) and patient identity. Each finding cites page, character span, quote and
   word boxes.
   Optionally, **MedGemma via LangExtract** (local Ollama) reads each page too. Its quotes must be found on the
   page, or the item is rejected; reworded quotes go to review. The two channels are then compared:
   `confirmed_both`, `conflict`, `llm_only_grounded`, `rules_only`. See
   [docs/decisions/0006](docs/decisions/0006-llm-grounding-and-reconciliation.md).
3. **Convert:** only accepted findings become FHIR resources: Patient, DocumentReference (the PDF, by SHA-256),
   Observation, Condition, MedicationAdministration (MAR doses documented as given), Procedure (stated as
   performed), one Encounter per document (stated arrival, admission, transfers; no inferred ends), and a
   Provenance for each. See [docs/decisions/0007](docs/decisions/0007-medications-procedures-encounters.md).
4. **Validate and load:** each resource is checked with the server's `$validate`. Failures are held back,
   along with anything that depends on them, and the rest loads. Everything ends up in `conversion-report.json`.
5. **Timeline and clinical course (viewer):** `doc2fhir-api` builds a patient timeline from the run's bundle and
   the FHIR server (read only). It shows printed lab flags and reference ranges, exact unit conversions with
   the original value kept, a separate "Awaiting review" list, and one timeline across all of a patient's
   documents. A model can write a short clinical course from the timeline events. Every sentence must cite its
   events and is checked; sentences that fail are rejected with a reason. See
   [docs/decisions/0008](docs/decisions/0008-clinical-course-summary.md).

## Citations: going from a FHIR resource back to the page

Every Observation, Condition, MedicationAdministration, Procedure and Encounter carries its citation in four places (real output from the test PDF):

```json
"meta": {
  "source": "urn:doc2fhir:document:35dfff38…92b82:page:2:chars:94-112",
  "tag": [{"system": "https://doc2fhir.local/fhir/CodeSystem/source-system", "code": "doc2fhir"},
          {"system": "https://doc2fhir.local/fhir/CodeSystem/grounding-status", "code": "exact"}, …]
},
"extension": [{
  "url": "https://doc2fhir.local/fhir/StructureDefinition/evidence-citation",
  "extension": [{"url": "page", "valuePositiveInt": 2}, {"url": "quote", "valueString": "Lactate 4.2 mmol/L"},
                {"url": "bbox", "valueString": "0.09804,0.12913,0.16235,0.14428"}, …]
}],
"identifier": [{"system": "https://doc2fhir.local/fhir/identifier/finding-id", "value": "…"}],
"derivedFrom": [{"reference": "DocumentReference/d2f-doc-35dfff38bddf6c6f19fd529e"}]
```

There is also a `Provenance` whose `entity` points at the DocumentReference of the PDF. See
[docs/decisions/0001](docs/decisions/0001-citations-on-every-resource.md).

## Quick start

```bash
uv sync

# Main program: extract + convert any clinical PDF to a cited FHIR R4 Bundle
uv run doc2fhir chart.pdf --out-dir out/
uv run doc2fhir chart.pdf --llm --model medgemma2:e4b                  # add the MedGemma channel (Ollama)
uv run doc2fhir chart.pdf --load --server http://localhost:8080/fhir   # validate and load to a FHIR server
uv run doc2fhir chart.pdf --extract-only                               # stop after findings.json

# Individual stage CLIs (when running stages separately)
uv run doc2fhir-extract chart.pdf -o chart.findings.json
uv run doc2fhir-fhir convert chart.findings.json                       # offline: bundle + report
uv run doc2fhir-fhir load chart.findings.json --server http://localhost:8080/fhir
```

### Synthetic test charts (dev/test script, separate from the main program)

```bash
uv run python scripts/make_chart.py --days 3 --seed 42 -o samples/chart_3day_sepsis.pdf
uv run python scripts/make_chart.py --days 18 --seed 42 -o samples/chart_18day_sepsis.pdf  # 100+ pages
uv run python scripts/make_chart.py --days 5 --seed 42 -o samples/chart_5day_sepsis.pdf    # 35 pages (benchmark)

# Time the LLM channel on chosen pages at different chunk sizes (needs Ollama; page 8 is a dense flowsheet)
uv run python scripts/llm_page_timing.py samples/chart_18day_sepsis.pdf --pages 8 --chunk-chars 1500 700
```

### Benchmark (MedGemma 2 vs older MedGemma, other open models and the rules alone)

The answer key is exhaustive for what doc2fhir can auto-accept: every catalog lab and vital value printed
(flowsheet cells and table cells included) and every catalog diagnosis mention, with the expected status
(ranges, targets, baselines, hemolyzed values, past or negated mentions must go to review). Each model is
recorded once; every arm (rules only, model output as is, model + grounding, rules + model) is scored
offline from the recording.

```bash
# record (resumable; one model at a time; --workers N when the server batches, e.g. on a GPU)
uv run doc2fhir-bench record samples/chart_5day_sepsis.pdf --model medgemma2:e4b --backend "M4 16 GB, Ollama"
# score every run recorded for this PDF and write the report (no model needed)
uv run doc2fhir-bench score samples/chart_5day_sepsis.pdf --out docs/benchmarks/2026-12-medgemma2
```

Free GPU/TPU: `bench/kaggle/prepare.sh` builds a folder to upload as a private Kaggle Dataset (wheels +
synthetic chart + answer key); `bench/kaggle/record.ipynb` records on a T4 with Ollama,
`bench/kaggle/record_tpu.ipynb` serves large models in bf16 on a TPU v5e-8 with vLLM (`--provider openai`).
Download the `runs.zip` they produce into `bench/runs/`, then score locally.

Find everything doc2fhir loaded:

```
GET /Observation?_tag=https://doc2fhir.local/fhir/CodeSystem/source-system%7Cdoc2fhir
GET /Provenance?target=Observation/d2f-<finding_id>
# effective-time-source tag: stated (full date-time with the value or its specimen header), page_date (time
# with the value, date from the page above) or note (time of the note the value is quoted in).
# Only values not timed by their note:
GET /Observation?_tag:not=https://doc2fhir.local/fhir/CodeSystem/effective-time-source%7Cnote
```

## Repository layout

| Path | What |
|---|---|
| `packages/cli` | `doc2fhir`: unified top-level CLI (`doc2fhir <pdf>`) orchestrating extract -> FHIR |
| `packages/contracts` | `doc2fhir-contracts`: data shapes for `findings.json`, `conversion-report.json`, and `answer-key.json` |
| `packages/extract` | `doc2fhir-extract`: PDF reading, rules and LLM channels, grounding, reconciliation |
| `packages/fhir` | `doc2fhir-fhir`: mapper, citations, validation, loading, report |
| `packages/api` | `doc2fhir-api`: local viewer API (upload, background runs, patient timeline, clinical-course summary) |
| `packages/bench` | `doc2fhir-bench`: record model runs, score them against `answer-key.json`, write the report |
| `scripts/` | Dev/test scripts (`make_chart.py`, `make_samples.py`) for generating synthetic PDFs + answer keys |
| `contracts/` | JSON Schemas generated from the contracts (checked in CI) |
| `docs/decisions/` | Design decisions |
| `docs/spikes/`, `spikes/` | Spike reports and their scripts (S0: LangExtract + MedGemma) |
| `tests/` | Unit tests on synthetic PDFs; recorded MedGemma outputs in `tests/cassettes/`; `-m live` runs against a FHIR server |

`extract` and `fhir` never import each other; both depend only on `contracts`. import-linter enforces this.

## Development

```bash
uv run pytest                      # unit tests (no server needed)
uv run pytest -m live              # against DOC2FHIR_FHIR_SERVER (default http://localhost:8080/fhir)
uv run ruff check . && uv run ruff format --check . && uv run mypy packages tests && uv run lint-imports
uv run python -m doc2fhir_contracts.schema contracts   # regenerate schemas after changing contracts
```

## Roadmap
1. ~~LangExtract + MedGemma (Ollama) channel with quote grounding~~ (done; ungrounded output is rejected).
2. ~~Comparison of the rules and MedGemma channels~~ (done: `confirmed_both`, `conflict`, `llm_only_grounded`,
   `rules_only`).
3. ~~Synthetic 100+ page chart generator with an exact `answer-key.json` contract~~
   (done as a standalone dev/test script in `scripts/make_chart.py`; scan/fax simulation deferred to OCR).
4. OCR for scanned pages (RapidOCR), with word boxes and scan/fax simulation.
5. Benchmark: recall, precision, unsafe acceptances, what the grounding blocks, edge cases, facts reaching
   FHIR, speed, scored against `answer-key.json` (`doc2fhir-bench`; first results in `docs/benchmarks/`).

## License
Apache-2.0. Codes in the concept catalog are widely used LOINC / SNOMED CT codes but have not been verified
against an official terminology release.
