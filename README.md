# doc2fhir

Turn clinical PDFs into FHIR R4 resources where **every resource is traceable to the exact words on the page**,
and every problem is flagged rather than guessed or silently dropped.

> Status: v0.1, early. Only the deterministic rules channel exists so far. The MedGemma/LangExtract channel,
> OCR for scanned pages, and the synthetic chart generator are next (see Roadmap).
> Synthetic data only. Not for clinical use.

## How it works

```
PDF ──► doc2fhir-extract ──► findings.json ──► doc2fhir-fhir ──► FHIR Bundle ──► FHIR server
        words + positions     findings with      deterministic     citations on     validate, hold back
        rules channel         citations          mapper            every resource   failures, report
```

1. **Read:** pypdfium2 gives the page text and a box for every character. Words keep their character
   offsets and their box on the page (0–1, top-left origin, page rotation applied).
2. **Extract:** the rules channel finds labs, vitals, blood pressure, diagnoses (with negation, family
   history, "history of" and uncertainty) and patient identity. Each finding cites page, character span,
   quote and word boxes.
3. **Convert:** only accepted findings become FHIR resources: Patient, DocumentReference (the PDF, by SHA-256),
   Observation, Condition, and a Provenance for each.
4. **Validate and load:** each resource is checked with the server's `$validate`. Failures are held back,
   along with anything that depends on them, and the rest loads. Everything ends up in `conversion-report.json`.

## Citations: going from a FHIR resource back to the page

Every Observation and Condition carries its citation in four places (real output from the test PDF):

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
uv run doc2fhir-extract chart.pdf -o chart.findings.json
uv run doc2fhir-fhir convert chart.findings.json                      # offline: bundle + report
uv run doc2fhir-fhir load chart.findings.json --server http://localhost:8080/fhir
```

Find everything doc2fhir loaded:

```
GET /Observation?_tag=https://doc2fhir.local/fhir/CodeSystem/source-system%7Cdoc2fhir
GET /Provenance?target=Observation/d2f-<finding_id>
```

## Repository layout

| Path | What |
|---|---|
| `packages/contracts` | `doc2fhir-contracts`: data shapes for `findings.json` and `conversion-report.json` |
| `packages/extract` | `doc2fhir-extract`: PDF reading, rules channel, grounding |
| `packages/fhir` | `doc2fhir-fhir`: mapper, citations, validation, loading, report |
| `contracts/` | JSON Schemas generated from the contracts (checked in CI) |
| `docs/decisions/` | Design decisions |
| `tests/` | Unit tests on synthetic PDFs; `-m live` runs against a FHIR server |

`extract` and `fhir` never import each other; both depend only on `contracts`. import-linter enforces this.

## Development

```bash
uv run pytest                      # unit tests (no server needed)
uv run pytest -m live              # against DOC2FHIR_FHIR_SERVER (default http://localhost:8080/fhir)
uv run ruff check . && uv run ruff format --check . && uv run mypy packages tests && uv run lint-imports
uv run python -m doc2fhir_contracts.schema contracts   # regenerate schemas after changing contracts
```

## Roadmap
1. LangExtract + MedGemma (Ollama) channel with quote grounding. Ungrounded output is rejected.
2. Comparison of the rules and MedGemma channels: `confirmed_both`, `llm_only_grounded`, `llm_ungrounded`,
   `rules_only`, `conflict`.
3. OCR for scanned pages (RapidOCR), with word boxes.
4. Synthetic 100+ page chart generator with an exact answer key and scan/fax simulation.
5. Benchmark: hallucination rate, accuracy, FHIR validity, latency.

## License
Apache-2.0. Codes in the concept catalog are widely used LOINC / SNOMED CT codes but have not been verified
against an official terminology release.
