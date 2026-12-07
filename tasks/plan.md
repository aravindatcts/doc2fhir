# doc2fhir project walkthrough and improvement plan

Implementation status and remaining decisions are tracked in [todo.md](todo.md). The findings below describe the original audit snapshot. See the [updated synthetic benchmark](../docs/benchmarks/local-rules-baseline.md) for the before-and-after comparison.

Reviewed December 7, 2026, against the current working tree. The tree includes an in-progress architecture refactor, so these findings describe the local snapshot. Product priorities below assume the next milestone is a local, synthetic-data pilot for developers and reviewers. The intended operator, downstream integration target, and acceptable review effort still need product validation.

## What the project does

doc2fhir turns clinical PDFs into structured FHIR R4 bundles and lets a reviewer trace the resulting clinical facts back to the PDF. The documented users are developers evaluating extraction and reviewers inspecting its output. Its value proposition is less time verifying extracted data, with visible evidence when a value, context, or mapping is uncertain. Time savings and suitability for other users are hypotheses to test. [Synthetic chart spec](../SPEC.md), [viewer spec](../SPEC-viewer.md)

```mermaid
flowchart LR
  PDF[Clinical PDF] --> CLI[Unified CLI]
  PDF --> UI[React reviewer workspace]
  UI --> API[FastAPI run service]
  API --> CLI
  CLI --> EX[PDF text and positions<br/>Rules and optional model]
  LLM[Configured model endpoint] <--> EX
  EX --> FN[Cited findings and issues]
  FN --> MAP[Deterministic FHIR mapper]
  MAP --> AR[Bundle and conversion report]
  AR --> ART[Run artifacts on disk]
  API --> DB[SQLite run metadata]
  ART --> API
  AR -. CLI validate and load .-> FHIR[FHIR server]
  FHIR -. Optional timeline reads .-> API
  API --> TL[Timeline and cited draft summary]
  TL --> UI
  KEY[Synthetic chart and answer key] --> BENCH[Offline scoring and model replay]
  FN --> BENCH
```

| Stage | What happens | Where to start reading |
| --- | --- | --- |
| Entry points | `doc2fhir` defaults to a rules-only offline run. The viewer uploads a PDF, explicitly starts extraction, and polls run status. Its adapter enables the configured model and uses offline FHIR conversion. | [CLI runner](../packages/cli/src/doc2fhir_cli/runner.py#L31), [run routes](../packages/api/src/doc2fhir_api/presentation/routes_runs.py#L24), [viewer adapter](../packages/api/src/doc2fhir_api/infrastructure/pipeline_adapter.py#L15) |
| Extraction | PDFium reads text with character offsets and page boxes. Rules interpret measurements, diagnoses, documented administrations, procedures, encounter events and patient identifiers. The model proposes candidates. Grounding checks the cited text and reconciliation compares the two channels. Findings carry status, citations, and review reasons. | [PDF reader](../packages/extract/src/doc2fhir_extract/pdf.py#L98), [extraction pipeline](../packages/extract/src/doc2fhir_extract/pipeline.py#L176), [grounding ADR](../docs/decisions/0006-llm-grounding-and-reconciliation.md) |
| FHIR conversion | Mappable findings become resources such as Observation, Condition, MedicationAdministration, Procedure and Encounter, linked to a Patient and source DocumentReference with provenance. Without an MRN, conversion yields an empty bundle with a report issue. The CLI can validate against a FHIR server, hold invalid resources and dependents, and load the rest by transaction or individual PUT fallback. | [Mapper](../packages/fhir/src/doc2fhir_fhir/mapper.py#L157), [loader](../packages/fhir/src/doc2fhir_fhir/loader.py#L48), [citation ADR](../docs/decisions/0001-citations-on-every-resource.md) |
| Storage and review | SQLite stores run metadata and references to PDFs and JSON on local disk. React synchronizes PDF navigation, findings, and the FHIR inspector, with search and evidence highlighting. | [API composition root](../packages/api/src/doc2fhir_api/bootstrap.py#L37), [artifact store](../packages/api/src/doc2fhir_api/infrastructure/artifact_store.py#L12), [React composition](../apps/viewer/src/App.tsx#L17) |
| Timeline and summary | The timeline combines a run or a patient's completed local runs with optional FHIR server reads. It marks review items, incomplete dates, and different sources. The summary model receives selected dated events, returns cited sentences, and the application applies deterministic checks before display. | [Timeline service](../packages/api/src/doc2fhir_api/application/timeline_service.py#L21), [summary ADR](../docs/decisions/0008-clinical-course-summary.md), [summary verifier](../packages/api/src/doc2fhir_api/domain/summary_verifier.py#L230) |
| Evaluation | A deterministic generator produces a synthetic PDF and an answer key. The benchmark can record model calls and replay them to compare rules-only, unguarded model, grounded model, and hybrid runs. Its headline scope covers catalog labs, vitals and diagnoses. | [Chart generator](../scripts/make_chart.py), [benchmark scorer](../packages/bench/src/doc2fhir_bench/score.py#L1) |

The workspace already has appropriate seams for this scope. `extract` and `fhir` share `contracts` and do not import each other. The CLI runner orchestrates them and the API reuses that runner through an adapter. The API has composition, presentation, application, domain and infrastructure boundaries. React has separate hooks for run state, document inspection and timelines. JSON Schema, OpenAPI and runtime response parsing already provide useful contract checks. Keep these boundaries and improve behavior at the existing seams. [Import rules](../pyproject.toml#L72), [CI](../.github/workflows/ci.yml), [viewer validators](../apps/viewer/src/shared/api/validators.ts)

## Findings that drive the plan

| Priority | Evidence | Effect on the product |
| --- | --- | --- |
| P0 | A local rules-only run against the 25-page seed-42 chart auto-accepted 184/549 eligible headline facts (34% recall), with 99.5% precision. The flowsheet slice was 1/283. The answer key flagged one historical diagnosis as an unsafe acceptance, and the scorer attributed one wrong FHIR resource. | Coverage varies substantially by layout. A cited result can still have the wrong context. Fix that case and measure coverage by document type before expanding claims about accuracy. [Benchmark scorer](../packages/bench/src/doc2fhir_bench/score.py#L1), [diagnosis rules](../packages/extract/src/doc2fhir_extract/rules.py#L463) |
| P0 | Using the existing summary fixture, the verifier returned no rejection reasons for a reversed trend and for a value paired with the timestamp of a different cited event. The check collects concepts, numbers and times across the citation set. | A sentence can have evidence chips while stating an unsupported relationship. Treat summaries as a secondary feature and require event-level checks for any supported sentence pattern. [Verifier](../packages/api/src/doc2fhir_api/domain/summary_verifier.py#L196), [summary fixture](../tests/test_summary.py#L29) |
| P1 | The viewer shows `needs_review` entries. The viewer spec defers accepting, rejecting and re-exporting findings. Offline conversion already distinguishes coded findings and holds from unsupported mappings. | A reviewer can explain a discrepancy today, but must resolve it outside the viewer. A review decision with an auditable re-export is the clearest next product slice. [Viewer scope](../SPEC-viewer.md#L256), [mapper](../packages/fhir/src/doc2fhir_fhir/mapper.py#L157) |
| P1 | OCR recovery in `extract_document` is opt-in through `ocr_fn`. The shared `run_pdf` entry point supplies no OCR callable. The repository has OCR/alignment code and tests for separate paths. | A scan-heavy intake workflow needs an explicit supported path and fixture-based evidence for recovery and highlight accuracy. Scan support can follow native-text evaluation if the pilot mainly uses digital PDFs. [OCR integration seam](../packages/extract/src/doc2fhir_extract/pipeline.py#L176), [runner call](../packages/cli/src/doc2fhir_cli/runner.py#L58), [OCR tests](../tests/test_ocr_align_async.py) |
| P1 | Worker concurrency is capped, but submitted jobs have no application queue cap. The worker's error handler covers extraction and excludes later artifact parsing and completion writes. Client error handling truncates exception text even though its comment promises path masking. | Bursts and late failures can produce opaque or stuck runs. Add bounded admission, stable error codes and terminal-state tests before increasing throughput. [Executor setup](../packages/api/src/doc2fhir_api/bootstrap.py#L62), [run lifecycle](../packages/api/src/doc2fhir_api/application/runs_service.py#L125), [error handling](../packages/api/src/doc2fhir_api/application/runs_service.py#L49) |
| P1 | Patient IDs derive from a shared identifier system and MRN, and patient timelines group local runs by that ID. The API's optional token gates the whole API, while the React JSON and PDF clients lack a token flow. | A shared or multi-source workflow needs a trusted identifier namespace, an explicit access model and a complete authenticated browser workflow. Per-source patient identity is especially important before merging across facilities. [Patient mapping](../packages/fhir/src/doc2fhir_fhir/mapper.py#L171), [timeline aggregation](../packages/api/src/doc2fhir_api/application/timeline_service.py#L54), [API access](../packages/api/src/doc2fhir_api/presentation/middleware.py#L32), [JSON transport](../apps/viewer/src/shared/api/http.ts#L16), [PDF reader](../apps/viewer/src/components/PdfPane.tsx#L52) |
| P2 | The working-tree README is a governance starter guide. The viewer spec describes a one-call upload/start operation, while the implementation uses upload `201` then start `202`. The benchmark prose says medication and procedure outputs cannot auto-accept, while the rules-only demo wrote 31 MedicationAdministrations and 3 Procedures. | Setup, integration and benchmark interpretation require reading several sources. Align entry-point docs and report language with exercised behavior before using them to onboard reviewers. [README](../README.md), [viewer spec](../SPEC-viewer.md#L7), [run routes](../packages/api/src/doc2fhir_api/presentation/routes_runs.py#L37), [benchmark report](../packages/bench/src/doc2fhir_bench/report.py#L218) |

## Recommended sequence

1. **Establish a quality baseline and fix known safety cases.** Check in a small synthetic evaluation matrix with independently labeled examples, document rules-only versus hybrid options, correct the observed diagnosis-context defect, and constrain summary relationships. Prioritize native-text flowsheets because the measured gap is large. Use the existing scorer and data contracts.
2. **Pilot one complete review-to-export workflow.** Start with accept or reject for one evidence-backed finding type. Save decisions separately from machine findings and regenerate a versioned offline bundle through the existing mapper. Measure reviewer time, agreement, unresolved findings, and exported evidence. Add job recovery before broader intake and add OCR if scanned pages are part of the pilot.
3. **Validate interoperability when a destination is known.** Agree on the FHIR target, required profiles and terminology, and patient identifier authority. Verify on a disposable synthetic environment. Shared access depends on resource authorization, authenticated PDF and JSON delivery, safe logging, retention, and approved model destinations. Evaluate those as a separate milestone once the deployment scope is chosen.

An extraction-first alternative makes sense if the intended operator mainly needs unattended bulk conversion. That moves flowsheet recovery and FHIR verification ahead of reviewer features, and requires thresholds for safety and recall across supported layouts. A review-first pilot is the recommendation while the accuracy and target customer are still uncertain, because it measures both workflow value and extraction gaps without requiring broad coverage up front.

## Measures and decisions

| Measure | How to use it |
| --- | --- |
| Extraction coverage and safety | Report recall, precision, unsafe accepts and review count by page type and channel. Require zero known unsafe exports on the checked regression cases. Set broader targets after expanding the baseline. |
| Reviewer efficiency | Time source lookup and decision completion per document against manual PDF review. Compare decision agreement and unresolved cases. Decide whether to expand based on measured time and error rates. |
| Conversion and provenance | Track accepted findings that reach FHIR, skipped/held reasons, and citations that navigate to the correct source. Measure model and FHIR errors separately from extraction omissions. |
| Operations | Track completion rate, queue wait, and p50/p95 runtime by pages and extraction mode. The historical four-page S0 model run averaged 44.1 seconds/page. Use a fresh recording with model, hardware and settings captured for any pilot commitment. [Recorded spike](../spikes/s0_langextract/results/summary.json) |

Product decisions to resolve before implementing the pilot are the first reviewer persona, the document types and scan mix they see most, the minimum useful set of findings, the acceptable time per document, and whether success means an offline bundle or an import into a named FHIR environment.

## Verification performed

- Python using the available virtual environment from a temporary working directory for tests: `python -m pytest -q -p no:cacheprovider <repo>/tests` gave **213 passed, 2 live tests deselected**. `ruff check`, `ruff format --check`, `mypy packages tests`, and `lint-imports` passed. Import Linter kept all seven contracts.
- Viewer using installed dependencies: `npm run check:arch`, `npm run typecheck`, `npm test` (**39 passed**) and `npm run build` passed. There was no interactive browser run.
- Regenerated JSON Schemas and OpenAPI in a temporary directory and compared all four files with `contracts/`. They matched. `git diff --check` passed.
- Generated a three-day synthetic PDF with `python scripts/make_chart.py --days 3 --seed 42 -o <temp>/chart.pdf`. `doc2fhir <temp>/chart.pdf --out-dir <temp>` produced 268 findings, 33 review items, and 470 FHIR resources including provenance and supporting records. `doc2fhir-bench score <temp>/chart.pdf --out <temp>/benchmark` produced the rules-only metrics above. This was a single synthetic chart and offline conversion. Live Ollama, a real OCR engine and a live FHIR server were outside this run.

The detailed, dependent task list is in [todo.md](todo.md).
