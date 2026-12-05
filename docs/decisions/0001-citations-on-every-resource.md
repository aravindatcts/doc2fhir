# 0001: Every FHIR resource carries a citation back to the source

Status: accepted (2026-12-05)

## Context
Downstream reviewers and systems must be able to go from any FHIR resource back to the exact place in the
source document it came from, and to search for everything a given document produced.

## Decision
Each converted resource carries its citation in four places:

| Where | What | Why |
|---|---|---|
| `meta.source` | `urn:doc2fhir:document:<sha256>:page:<n>:chars:<start>-<end>` | Standard FHIR element for "where this came from". No `#`: HAPI appends `#<request-id>` to `meta.source`. |
| `meta.tag` | `doc2fhir` marker, extraction channel, grounding status, finding status | Searchable with `_tag`; separates doc2fhir data from other data on a shared server. |
| `evidence-citation` extension | document hash, page, char span, quote, word boxes, channel, grounding status/score | Full detail, including positions for highlighting on the page. A finding can have several citations. |
| `Provenance` | `target` = the resource, `entity.what` = DocumentReference of the PDF, plus the citation extension | Standard FHIR provenance chain. |

Plus:
- `identifier` (`.../identifier/finding-id`) ties each resource to its finding in `findings.json`.
- Observations have `derivedFrom`, and Conditions have `evidence.detail`, both pointing at the DocumentReference.
- The DocumentReference identifier is the SHA-256 of the PDF.

## Consequences
- Resource ids are deterministic (`d2f-<finding_id>`), and loading uses PUT, so reloading is idempotent.
- Extension URLs live under `https://doc2fhir.local/fhir/StructureDefinition/`. They aren't published as
  StructureDefinitions yet, so a validator may warn about them. Warnings are kept in the conversion report.
