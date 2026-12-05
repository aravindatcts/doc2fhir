# Rules for agents working in this repo

- Read `README.md` and `docs/decisions/` first.
- Never touch the CostReviewer repo (`../CostReviewer`). Read-only reference at most; don't copy its code.
- Synthetic data only. Never add real patient documents or PHI to the repo, tests or logs.
- The LLM never writes FHIR. Values and units come from source text. Ungrounded LLM output is rejected
  (decision 0002).
- Flag, never guess (decision 0003). Every skipped, held-back or failed item needs a reason in the report.
- Every FHIR resource must carry citations (decision 0001).
- `extract` and `fhir` must not import each other (import-linter).
- After changing `packages/contracts`, regenerate `contracts/*.schema.json`.
- Before finishing:
  `uv run ruff check . && uv run ruff format --check . && uv run mypy packages tests && uv run lint-imports && uv run pytest`.
  Report actual results; don't claim passes that weren't run.
- The shared HAPI at localhost:8080 is used by other projects. Never delete data there, and don't start or
  stop its services.
