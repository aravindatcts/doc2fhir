# 0003: Flag problems, never guess or drop silently

Status: accepted (2026-12-05)

## Decision
| Situation | Behaviour |
|---|---|
| Unit missing and the concept has several possible units | Finding set to `needs_review` (`unit_missing`), not converted |
| Unit missing but the concept has one inherent unit (heart rate /min) | Unit applied, recorded as `unit_not_stated_inherent_unit_applied` |
| Time stated without a time zone | FHIR element keeps the date only; full stated time goes in the `stated-effective-time` extension; warning issued. `--assume-timezone` keeps the full time and logs an info issue. |
| No timestamp at all | Warning `missing_effective_time` |
| Negated mention ("No evidence of acute kidney injury") | Finding kept as `accepted` with polarity `negated` in findings.json, but not converted: skipped as `negated_mention` in the conversion report. `--emit-refuted-conditions` converts it to a Condition with verificationStatus `refuted` instead (see below) |
| Family-history, historical or uncertain mention | `needs_review`, not converted |
| Page without a text layer | Warning `no_text_layer` (OCR not implemented yet) |
| Validation error on a resource | Resource held back, together with everything that depends on it; the rest loads |
| Server rejects the whole transaction | Resources loaded one by one in dependency order; each outcome recorded |
| Medication not documented as given (held, discontinued, due, ordered…) | `needs_review` (`medication_not_administered:<status>`), not converted. See decision 0007 |
| Medication dose, route or status not in the source sentence (LLM) | `needs_review` (`dose_not_in_source`, `route_not_in_source`, `status_not_in_source:<status>`) |
| Medication administration without a time | Skipped as `medication_administration_without_time` |
| Procedure not stated as performed (planned, ordered, canceled…) | `needs_review` (`procedure_not_performed:<status>`), not converted |
| Location stay whose end is not stated | Encounter `location.period` has no end; shown as "end not stated". Never taken from the next move |
| Encounter without a stated discharge | Encounter `status` is `unknown`, `period.end` is not set |

Every skipped, held-back or failed item appears in `conversion-report.json` with a reason. All validation
messages are kept, including warnings and information.

## Negated diagnoses are not converted by default (2026-12-06)
Previously a negated mention became a Condition with verificationStatus `refuted`. That is valid FHIR, but
viewers (including ours) and plain `Condition?patient=…` searches often ignore verificationStatus. A refuted
Condition then reads as a diagnosis the patient does not have, and the citation quote ("acute kidney injury")
does not show the negation either. So negated mentions now stay in findings.json and are reported as
`negated_mention`. Consumers that do filter on verificationStatus can ask for refuted Conditions with
`--emit-refuted-conditions`.
