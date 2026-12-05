# 0005: Loading into a shared HAPI server

Status: accepted (2026-12-05)

## Context
The default target is the existing local HAPI FHIR 7.6.0 server at `http://localhost:8080/fhir`, which other
projects also use.

## Decision
To keep doc2fhir data separate on a shared server:
- every resource is tagged `https://doc2fhir.local/fhir/CodeSystem/source-system|doc2fhir`;
- all identifiers use doc2fhir systems (`.../identifier/mrn`, `.../finding-id`, `.../document-sha256`), so
  doc2fhir never matches or merges with another project's Patient records;
- ids are prefixed `d2f-`.

doc2fhir never deletes data on the server. Removing doc2fhir data is a manual step: search by tag, then delete.

The server URL is configurable (`--server`, `DOC2FHIR_FHIR_SERVER`), so a dedicated server can be used later
without code changes.
