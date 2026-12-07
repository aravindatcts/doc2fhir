# doc2fhir

doc2fhir turns synthetic clinical PDFs into FHIR R4 bundles. In the local viewer, you can trace extracted findings to page highlights, examine the FHIR resources, review flagged laboratory findings, and download an offline bundle for a specific review revision.

## Start with a synthetic chart

Run these commands from the repository root.

```bash
uv sync --locked
uv run python scripts/make_chart.py --days 3 --seed 42 -o samples/chart_3day_sepsis.pdf
uv run doc2fhir samples/chart_3day_sepsis.pdf --out-dir out/demo
uv run doc2fhir-bench score samples/chart_3day_sepsis.pdf --out out/demo/benchmark
```

The CLI defaults to deterministic rules and writes findings, a FHIR bundle, and a conversion report. Add `--llm` for the configured Ollama/LangExtract channel. Install the optional OCR extra with `uv sync --locked --all-packages --extra ocr`, then add `--ocr` to either extraction CLI. OCR findings require review and patient identity comes from the native text layer.

## Open the reviewer workspace

Start the API in one terminal, then run the viewer in another.

```bash
uv run doc2fhir-api --no-fhir-server
```

```bash
cd apps/viewer
npm ci
npm run dev
```

Open the printed Vite URL, upload the generated chart, and select **Start Extraction**. The API saves uploads with `POST /api/runs` (201) and starts work with `POST /api/runs/{run_id}/start` (202). The viewer polls until the run finishes. The API uses the configured Ollama model for the hybrid extraction path and retains rules output if a page model call fails. Configure the API through [.env.example](.env.example). If a local API token is configured, enter it when the viewer prompts to connect. The connection uses the existing single-operator token.

After opening a completed run, choose **Review laboratory findings** in the extracted information pane. Select a lab to see the source highlight, enter a reason, and record an available decision. Eligible evidence-backed items can be accepted. Lab items with other safety holds can be rejected. The review saves separately from the extraction. **Download reviewed FHIR** and **Download conversion report** use the current review revision. Timeline and summary views use the original run artifacts.

The viewer creates offline bundles and reads a configured FHIR server for timeline comparison. The separate CLI `--load --server <url>` path validates and writes bundles to an explicitly chosen FHIR environment. Use synthetic fixtures for these workflows.

## Repository map

| Path | Responsibility |
| --- | --- |
| [packages/extract](packages/extract) | PDF text and boxes, rules, model grounding, and reconciliation |
| [packages/contracts](packages/contracts), [contracts](contracts) | Shared Python models, JSON Schema, and OpenAPI |
| [packages/fhir](packages/fhir) | Deterministic conversion, cited FHIR, validation, and loading |
| [packages/cli](packages/cli), [packages/api](packages/api) | CLI orchestration, local runs, review decisions, timeline, and summaries |
| [apps/viewer](apps/viewer) | React PDF, timeline, FHIR, and laboratory review workspace |
| [packages/bench](packages/bench), [scripts](scripts), [tests](tests) | Synthetic data, benchmark recording and replay, and regression checks |

See the [walkthrough and findings](tasks/plan.md), [benchmark baseline](docs/benchmarks/local-rules-baseline.md), [viewer API spec](SPEC-viewer.md), and [architecture decisions](docs/decisions). The [engineering setup guide](docs/engineering/agent-setup.md) covers agent governance.

## Verification

The [CI workflow](.github/workflows/ci.yml) lists the Python, frontend, architecture, and schema checks. The default test suite uses synthetic fixtures, recorded outputs, and test doubles. Run `pytest -m live` only with an explicitly selected disposable FHIR server.
