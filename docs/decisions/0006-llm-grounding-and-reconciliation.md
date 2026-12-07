# 0006: LLM channel grounding rules and channel reconciliation

Status: accepted (2026-12-05). Based on spike S0 ([report](../spikes/S0-langextract-medgemma.md)).

## Context
Spike S0 ran MedGemma (`medgemma2:e4b` on Ollama) through LangExtract 1.7.2 on 3 synthetic documents. It showed:
- LangExtract's `match_fuzzy` and `match_lesser` alignment can attach a made-up item to nearby real text.
  Trusting those spans would have accepted fakes.
- Most missed items were real facts that the model **reworded** ("Lactate 2.1" for "Lactate improved from 4.6
  to 2.1 mmol/L"). Rejecting them loses recall; accepting them breaks the "exact words" promise.
- The model sometimes adds a unit that isn't on the page (`MAP 66 mmHg`), and gets context wrong
  ("Rule out acute respiratory failure" labelled negated; an invalid polarity value "suspected").

This refines decision 0002.

## Decision

### Grounding an LLM extraction (one page at a time)
| How the quote was found | Grounding status | Result |
|---|---|---|
| LangExtract `match_exact` span | exact | can be accepted |
| Our own exact or whitespace/case-normalized search | exact / normalized | can be accepted |
| Our fuzzy search (rapidfuzz, score ≥ 90) | fuzzy | needs review |
| All quote words found within one sentence (≤ 15 words) | fuzzy, `reworded_quote_words_in_one_sentence` | needs review |
| Anything else, including LangExtract fuzzy/lesser spans we can't confirm | — | **rejected**, issue `llm_ungrounded_rejected` |

LangExtract's span is used only when it reports `match_exact`; otherwise we search ourselves.

### Values, units and context
- A measurement value must be a whole number token inside the cited span, or the item is rejected
  (`llm_value_not_in_source`). If the model put the unit in the value ("0.04 mcg/kg/min"), the number is split
  off first and the unit is checked as below.
- What was measured (the concept, hence the code) comes from the page, not from the model's `name`: it is the
  nearest catalog label before the value on its line. The label must be inside the quote with no other number
  between it and the value, or the finding goes to review (`label_not_in_quote`, `value_not_next_to_label`).
  If the model's name is a different concept, the page's concept is kept and the finding goes to review
  (`concept_disagreement`). If there is no catalog label before the value, the finding has no code and goes to
  review (`concept_not_in_source` when the model named a catalog concept, else `concept_not_in_catalog`).
  This closed a gap where "Platelets 96" named "heart rate" was accepted as heart rate 96 /min.
- A unit must appear in the span. A unit the model added is ignored and the finding goes to review
  (`unit_not_in_source`), except for a concept's inherent unit (e.g. `/min` for heart rate).
- For diagnoses, the finding's polarity, experiencer and certainty come from the deterministic context rules.
  The model's labels are kept in `attributes`; any disagreement sends the finding to review
  (`context_disagreement`). Attribute values outside the allowed set go to review (`invalid_attribute`).
- Medications and procedures are kept for review (`no_terminology_for_kind`) until there is a terminology for them.

### Reconciling the rules and LLM channels (per page)
Findings match when they have the same concept (code, or label if no code) and overlapping spans.

| Status | Meaning | Result |
|---|---|---|
| `confirmed_both` | both channels found it and agree | merged: rules finding + both citations |
| `conflict` | both found it but value or context differs | needs review, reason lists the differences |
| `llm_only_grounded` | only the LLM found it (grounded) | needs review by default; `--llm-only-policy accept_if_exact` keeps exact/normalized ones accepted |
| `rules_only` | only the rules found it | unchanged |

Nothing is dropped during reconciliation. Every finding keeps every citation, and the reconciliation status
is written to FHIR `meta.tag`.

### Failures
If the model fails on a page, that page keeps its rules findings and gets an `llm_failed` warning. The model is
unloaded from Ollama after the run unless `--keep-loaded` is given.

## Consequences
- No fake item can be accepted, as long as fakes don't exactly match text on the same page.
- Reworded real facts cost a human review instead of being lost.
- Speed (≈ 44 s per page on a 16 GB Mac in S0) makes the LLM channel a batch step. `--llm-skip-covered` lets
  it skip pages the rules already cover well.
