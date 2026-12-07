# 0008: Clinical-course summary, written by a model and checked sentence by sentence

Status: accepted (2026-12-07). Implemented in `packages/api/src/doc2fhir_api/domain/summary_verifier.py`. So far it has been
tested only with a stubbed model; the local model has not been run against it.

## Context
The patient timeline shows every fact with its citation, but a clinician reading a 3-day chart wants a short
course first ("presented with…, treated with…, moved to…"). A language model writes such text well. It can also
add numbers, drugs or diagnoses that are not in the chart.

Decisions 0002/0006 keep the model away from FHIR: values come from the page, and ungrounded output is
rejected. This decision applies the same rule to generated prose. The summary is display text in the viewer.
It never becomes FHIR and is never loaded to a server.

## Decision

### The model sees only timeline events
- **Input.** The prompt lists the run's dated timeline events, one line each:
  `E12 | 2026-11-09 05:55 | lab | Lactate | 4.6 mmol/L | final H`.
  - The model never sees the PDF.
  - Items held for review, undated items and superseded server copies are not sent: they are not facts on the
    timeline.
- **Restated facts.** The same value restated in several documents is one line.
- **Cap of 300 lines.** Over the cap, every non-measurement event is kept (drugs, procedures, diagnoses,
  moves). Each test keeps its first, last, lowest and highest values.
- **Output.** The model must return JSON, `{"sentences": [{"text": "...", "events": ["E1", "E7"]}]}`. Each
  sentence cites the events it is based on.

### Every sentence is checked against the events it cites
A sentence is **accepted** only if all of the following hold:

| Check | Rejection reason |
|---|---|
| It cites at least one event, and every id is in the prompt | `no_cited_events`, `unknown_event:<id>` |
| It cites at most 12 events (more cannot be checked meaningfully) | `too_many_cited_events` |
| Every time (`06:30`) is the time (or end time) of a cited event | `time_not_in_cited_events:<t>` |
| Every date (`11/09`) is the date (or end date) of a cited event | `date_not_in_cited_events:<d>` |
| Every other number is in a cited event: its value, label, unit, code display, page quotes, printed reference range, or the parts of its time | `number_not_in_cited_events:<n>` |
| Every catalog concept it names (test, diagnosis, drug, procedure) is the concept of a cited event, or named in its label or quote | `concept_not_in_cited_events:<name>` |
| Supported lab and vital measurements use the named concept, value, recognized unit and stated time of the same cited event | `measurement_not_in_cited_event` |
| A supported from/to trend agrees with the ordered values of two cited events with the same code and unit | `unsupported_trend`, `trend_direction_mismatch`, `trend_not_in_cited_events` |
| Known unsupported causal and interpretive wording is held | `unsupported_relationship` |

- **Short aliases.** Aliases of 3 characters or fewer (MAP, HR, AKI) count only when written in capitals.
  So the English word "map" is not the MAP test.
- **Derived numbers are rejected.** A duration ("over 36 hours"), a total or a percentage change is rejected
  even when the arithmetic is right, because it is not written anywhere.

Rejected sentences are kept in the result with their reasons. The viewer shows them only under a
"Rejected sentences" disclosure, struck through, never as the summary.

### Statuses
| Status | Meaning |
|---|---|
| `ok` | at least one sentence accepted |
| `no_grounded_sentences` | the model answered, but no sentence passed |
| `model_output_not_parsed` | the answer was not the expected JSON; nothing is shown |
| `model_error` | the model could not be reached or failed (not stored; try again) |
| `no_events` | the timeline has no dated events; the model is not called |

### API and storage
- `POST /api/runs/{run_id}/summary` builds the run's timeline, calls the summary model, checks the result and
  stores it as `clinical-summary.json` in the run's session directory.
  - `409`: the run is not complete, or a summary is already being written for it.
  - `404`: the run is unknown.
- `GET /api/runs/{run_id}/summary` returns the stored summary for the current extraction and verifier version. It returns `404` when a new summary is needed.
- **Model.** The default is `medgemma2:e4b` on local Ollama: `doc2fhir-api --summary-model …`,
  `--ollama-url …`. An OpenAI-compatible adapter (`openai_llm`) exists for a hosted endpoint.
- **Scope.** A summary is per run (per document). The "all documents for patient" timeline does not have one.

### What the viewer shows
- The notice describes supported checks and directs readers to the cited events for context.
- Accepted sentences, each followed by chips for its cited events. A chip selects the event, with its page
  highlight and FHIR resource.
- The model name, and the counts of accepted sentences, rejected sentences and events sent.

## Limits (what the checker does not catch)
- **Free-text wording.** The checks recognize a bounded set of measurement and relationship patterns. Other phrasing can still require manual verification.
- **Numbers written as words.** "Two doses" is not checked.
- **Concepts outside the catalog.** A drug or diagnosis not in the catalog is not recognised, so it is not
  checked. The catalog covers what the rules channel codes.
- **Selection.** The model chooses what to mention. An important event can be left out, and the checker
  cannot tell. The timeline itself remains the complete record.
- **Shared values.** Event-level pairing applies to supported lab and vital patterns. Other event types retain the citation-set token checks.

## Consequences
- The summary is a reading aid over the cited timeline, not a source of facts. Every fact in an accepted
  sentence can be traced, in one click, to an event and from there to the page.
- Tests use a stub model (`tests/test_summary.py`). No test or CI step calls a real model.
- A model run on the sample charts, and a measure of how often each check fires, are still to be done.
