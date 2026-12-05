# 0003: Flag problems, never guess or drop silently

Status: accepted (2026-12-05)

## Decision
| Situation | Behaviour |
|---|---|
| Unit missing and the concept has several possible units | Finding set to `needs_review` (`unit_missing`), not converted |
| Unit missing but the concept has one inherent unit (heart rate /min) | Unit applied, recorded as `unit_not_stated_inherent_unit_applied` |
| Time stated without a time zone | FHIR element keeps the date only; full stated time goes in the `stated-effective-time` extension; warning issued. `--assume-timezone` keeps the full time and logs an info issue. |
| No timestamp at all | Warning `missing_effective_time` |
| Negated, family-history, historical or uncertain mention | Negated becomes a refuted Condition; the others are `needs_review` and not converted |
| Page without a text layer | Warning `no_text_layer` (OCR not implemented yet) |
| Validation error on a resource | Resource held back, together with everything that depends on it; the rest loads |
| Server rejects the whole transaction | Resources loaded one by one in dependency order; each outcome recorded |

Every skipped, held-back or failed item appears in `conversion-report.json` with a reason. All validation
messages are kept, including warnings and information.
