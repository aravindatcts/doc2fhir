# 0007: Medications, procedures and encounters as FHIR

Status: accepted (2026-12-06). Implemented in three steps: medications, procedures, encounters.

## Context
Until now only labs, vitals and diagnoses became FHIR. The core events of an inpatient stay were missing from
the patient timeline: antibiotics, fluids and pressor doses, lines and tubes, and the moves between the ED, the
ICU and the floor. The LLM channel already extracted `medication` and `procedure` items, but they always went
to review (`no_terminology_for_kind`).

Decisions 0001 (citations), 0002/0006 (the LLM never writes FHIR; values come from the page) and 0003 (flag,
never guess) apply unchanged.

## Decision

### Medications: only documented administrations
| Source | Result |
|---|---|
| MAR row with status `Given` | MedicationAdministration, `status` completed |
| MAR row with status `Started` or `Rate change` | MedicationAdministration, `status` in-progress |
| MAR row with any other status (Held, Discontinued, Stopped, Due…) | `needs_review`, `medication_not_administered:<status>` |
| MAR row without a dose ("-") | `needs_review`, `dose_not_stated` (as well as the status reason) |
| Drug not in the catalog | `needs_review`, `concept_not_in_catalog` |
| Administration without a time | skipped, `medication_administration_without_time` (`effective[x]` is required) |
| LLM item whose dose is not in its quote | `needs_review`, `dose_not_in_source` |
| LLM item whose route is not in its quote | `needs_review`, `route_not_in_source` |
| LLM item without a status, or whose status word is not in its sentence | `needs_review`, `status_not_stated` / `status_not_in_source:<status>` |
| LLM item with a status other than given | `needs_review`, `medication_not_administered:<status>` |

Orders, home-medication lists and narrative mentions are not administrations. They stay in findings.json for
review; they do not become MedicationRequest or MedicationStatement.

MAR rows are read only on a page with a MAR header line (Time / Medication / Dose / Route / Status). The time is
the page's date plus the row's time, tagged `effective-time-source` `page_date`.

Mapping:
- `medicationCodeableConcept`: RxNorm ingredient code (each RxCUI checked on RxNav) and the drug as written.
- `dosage.text` as written; `dosage.route` as a SNOMED route code (IV, PO, SQ/SC, IM), or text only if unknown.
- `dosage.dose` for a dose; `dosage.rateQuantity` when the unit is per time (`mcg/kg/min`, `mL/h`).
- "units" (heparin, insulin) keeps the unit as written with no UCUM code: USP units and international units
  are not the same unit, and the page does not say which.
- `supportingInformation`: the source DocumentReference. Citations and Provenance as for every resource.

On the timeline, each drug is one lane from its first to its last administration ("documented", never
"active"). Rates are a trend per drug and unit, so a pressor titration shows as a line. Single doses are not a
trend.

### Procedures: only procedures stated as performed
| Source | Result |
|---|---|
| Heading `<procedure> - MM/DD/YYYY HH:MM` on a page titled "PROCEDURE NOTE(S)" | Procedure, `status` completed, `performedDateTime` = the heading's time |
| Such a heading for a procedure not in the catalog | `needs_review`, `concept_not_in_catalog` |
| LLM item with a performed-word in its sentence (placed, inserted, performed, done, intubated…) | can be accepted (still `llm_only` → review by default) |
| LLM item whose status is planned, ordered, canceled, declined or historical | `needs_review`, `procedure_not_performed:<status>` |
| LLM item whose status word is not in its sentence | `needs_review`, `status_not_in_source:<status>` |
| Rules and LLM disagree on the status | `needs_review`, `channel_conflict:status(…)` |

Catalog (SNOMED CT, each code checked active in the 2026-07 International Edition): central venous catheter
233527006, arterial line 392247006, urinary (Foley) catheter 410024004, endotracheal intubation 112798008,
bronchoscopy 10847001. `Procedure.report` points to the source DocumentReference. Nothing else (outcome, body
site, performer) is filled in.

### Encounters: one per document, rules only
Read only when a full date-time is written with the event:
- dated timeline lines: `<date time> Arrival in …`, `Admitted to …`, `Transferred to …`, `Discharged …`;
- face-sheet fields: `Arrival:`, `ICU admit:`, `Admission:`, `ICU transfer out:`, `Discharge:`, with the
  encounter number from `Encounter: <id>`.

The same event stated twice on a page (field and timeline line, same event and time) is one finding citing
both; the more specific location as written is kept ("Medical ICU, bed 12" over "ICU").

All accepted events of a document become one Encounter:
- `identifier`: the encounter number as written. Two different numbers in one document: nothing is converted
  (`multiple_encounter_ids_in_document`).
- `class`: IMP if an admission is stated, EMER if only an arrival, otherwise v3-NullFlavor UNK.
- `status`: `finished` only if a discharge is stated, otherwise `unknown`.
- `period.start`: the first arrival or admission; `period.end`: the discharge, only if stated.
- `location[]`: one stay per arrival, admission or transfer, with `location.display` as written and the
  stay's own citations. A stay ends only where an end is stated ("ICU transfer out" ends the latest stay at a
  location named "ICU"). **An admission to the ICU does not end the ED stay**; the timeline draws it open,
  "end not stated".
- Stated times without a zone go on the primitive's own extension (`period._start`, `period._end`).
- One Provenance per event, all targeting the Encounter.

Encounters are read by rules only, so the LLM prompt (and the benchmark recordings) stay the same. On the
timeline, each stay is an event ("Location: Medical ICU, bed 12") and a location lane.

## Consequences
- The 3-day sample chart gives 31 MedicationAdministrations (7 MAR rows stay in review with a reason),
  3 Procedures and 1 Encounter with ED → Medical ICU → floor. On the 5-day chart the rules channel matches
  the answer key exactly for these kinds (41/41 administrations, 3/3 procedures, 4/4 encounter events).
- Doses written in a way the MAR parser does not know become an issue (`mar_row_not_parsed`), not a guess.
- Adding a drug means adding it to the catalog with a checked RxCUI; unknown drugs are never coded.
