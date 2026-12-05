# Spike S0: LangExtract + MedGemma with quote grounding

Date: 2026-12-05 · Branch: `spike/s0-langextract-medgemma` · Code: `spikes/s0_langextract/` ·
Raw results: `spikes/s0_langextract/results/`

## Verdict
**Pass on both criteria.** LangExtract becomes the core of the MedGemma channel, but **only with our own
grounding rules on top**. LangExtract's loose alignments are not safe as grounding by themselves (finding 1).

| Criterion | Target | Result |
|---|---|---|
| Model follows LangExtract's output format | ≥ 90% of chunks | **4 / 4 (100%)** |
| Planted fake items auto-accepted | 0% | **0 / 28** |

## Setup
- **Model:** Ollama tag `medgemma2:e4b`. Ollama reports family `gemma4`, 8.0B parameters, `nvfp4`
  quantization, MLX runner, 7.4 GB loaded.
- **LangExtract:** 1.7.2 with its Ollama provider. Settings: temperature 0, `num_ctx` 8192, 1,500-character
  chunks (one chunk per page here), one worker, one pass.
- **Few-shot:** one synthetic example paragraph, separate from the test text.
- **Test set:** 3 synthetic PDFs, 4 pages (ED note, lab report, ICU progress note), with a hand-written answer
  key of 37 items. Digital text layer only, no scans.
- **Hardware:** Apple M4, 16 GB. HAPI FHIR was running alongside.

## Results

| Measure | Result |
|---|---|
| Extractions returned | 52 |
| LangExtract alignment | exact 42 · fuzzy 4 · lesser 6 · none 0 |
| Our independent quote search | exact 47 · not found 5 |
| Same span from both methods (when both found one) | 46 of 47 |
| Decisions | accepted 46 · needs review 1 · rejected (not on page) 5 |
| Answer-key recall (accepted items only) | **32 / 37 (86%)**: diagnosis 8/8, lab 12/13, vital 7/9, medication 4/6, procedure 1/1 |
| Diagnosis context in the answer key (negation, family) | 8 / 8 (but see finding 3 for two errors outside the key) |
| Compared with the rules channel | both agree 26 · MedGemma only 14 · rules only 2 · conflicting value 0 |
| Speed | 4 calls, 25–69 s each (the first includes model load), **mean 44 s per page** |

## Findings

### 1. LangExtract's own alignment attaches text that isn't on the page
Seven made-up items were run through LangExtract's aligner on every page: absent diagnoses, an absent drug, an
absent lab, and real lab names with values not on the page. 28 cases in total. LangExtract gave a page location
to 4 of them:

| Made-up item | LangExtract status | Text it was attached to |
|---|---|---|
| `meropenem 1 g IV` | match_fuzzy | `1.25 g IV` (vancomycin's dose) |
| `Lactate 6.8 mmol/L` | match_fuzzy | `Lactate improved from 4.6 to 2.1 mmol/L` |
| `Lactate 6.8 mmol/L` | match_lesser | `Lactate` (lab report) |
| `heart rate of 140` | match_lesser | `Heart rate of` |

Accepting any item that has a LangExtract location would have let these through.

**Rule adopted:**
- An item counts as grounded only if LangExtract's match is **exact**, or **our own search** finds the quote.
- The value must then appear as a whole token inside the matched text.

Result: 25 made-up items rejected as not on the page, 3 rejected because the value wasn't in the matched
text, **0 accepted**. On real extractions, our search also corrected one LangExtract span (`chest pain`,
match_lesser).

### 2. Every recall loss comes from the model rewording the text
All 5 real facts that were rejected or sent to review were reworded by the model, so their exact text isn't
on the page:

| Page says | Model returned | Outcome |
|---|---|---|
| `30 mL/kg lactated Ringer's bolus` | `lactated Ringer's bolus 30 mL/kg` | rejected |
| `MAP remained 58` | `MAP 58` | rejected |
| `norepinephrine started at 0.08 mcg/kg/min via …` | `norepinephrine 0.08 mcg/kg/min via …` | rejected |
| `norepinephrine, now 0.04 mcg/kg/min` | `norepinephrine 0.04 mcg/kg/min` | rejected |
| `Lactate improved from 4.6 to 2.1 mmol/L` | `Lactate 2.1 mmol/L` | rejected |
| `MAP 66` | `MAP 66` with unit `mmHg` (not on the page) | needs review |

The strict rule did its job: none of these could be traced word for word. The cost is recall on reworded
facts. The last row is the model adding an attribute (a unit) that isn't in the document, which the unit check
caught.

### 3. Clinical context errors from the model
Two clinically meaningful errors among 19 diagnosis extractions, neither of them in the answer key:
- **`Rule out acute respiratory failure` was marked `negated`.** "Rule out" means uncertain, not absent. Mapped
  directly, this becomes a *refuted* Condition, which is wrong. The rules channel treats "rule out" as
  uncertain, so comparing the two channels would flag a conflict.
- **`acute kidney injury` was given polarity `suspected`**, which isn't an allowed value. Attribute values need
  validating against the allowed set.
- Minor: `prerenal` ("likely prerenal from sepsis") was marked `certain`. Symptoms such as cough and fever were
  extracted as `diagnosis`, because the prompt has no symptom class.

### 4. Compared with the rules channel
- **26 items found by both.**
- **14 found only by MedGemma.** These are things the rules catalog doesn't cover: symptoms, imaging findings,
  family history, urine output, plus `Heart rate of 122` (wording the rules don't match).
- **2 found only by the rules:** `MAP 66` (sent to review on the MedGemma side) and `sepsis` in "likely
  prerenal from sepsis".

This supports running both channels and comparing them.

### 5. Speed is the main problem
44 seconds per page means a **100-page chart would take about 70 minutes**, running on one GPU. Options to
evaluate:
- skip MedGemma on pages the rules fully cover (lab tables);
- process only narrative sections;
- try a smaller model or quantization;
- reuse the cached prompt prefix.

## Limitations
- **Very small sample:** 4 pages, 37 answer-key items, one run. Percentages are indicative only, with no
  statistical claims.
- **Clean synthetic text:** digital text layer, no scans, and the same author wrote the documents and the
  answer key.
- **Answer key is incomplete,** so items outside it are reviewed by hand above rather than scored as errors.
- **Model identity** is as reported by Ollama for the local tag.

## Next steps
1. Build the MedGemma channel into `doc2fhir-extract` using the adopted rule:
   - LangExtract exact match or our own match;
   - value and unit must be inside the matched text;
   - fuzzy matches go to review;
   - unlocated items are rejected.
2. Validate attribute values (polarity, experiencer, certainty, status). Treat "rule out" and "possible" as
   uncertain, never negated.
3. **Component grounding for reworded items:** if the name, value and unit each appear within one sentence,
   send to review instead of rejecting. This should recover finding 2's cases without auto-accepting them.
4. Compare the two channels (the 5 statuses) and turn context disagreements into conflicts.
5. Re-run on the 100+ page generator charts with scans, and measure speed options (finding 5).
