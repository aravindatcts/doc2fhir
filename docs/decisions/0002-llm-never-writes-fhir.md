# 0002: The LLM never writes FHIR, and ungrounded output is rejected

Status: accepted (2026-12-05)

## Decision
- FHIR resources are produced only by the deterministic mapper in `doc2fhir-fhir`, from accepted findings.
- Any LLM channel (planned: MedGemma through LangExtract) returns quotes. A finding is kept only if its quote is
  found in the page text:
  - **exact or normalized** match: can be accepted;
  - **fuzzy** match: needs review, never auto-accepted;
  - **not found**: rejected as a hallucination.
- Values and units are always read from the matched source text, never from the model's wording.

## Why
These rules make it impossible for a model to add a clinical fact that isn't on the page, and they keep
every value traceable.
