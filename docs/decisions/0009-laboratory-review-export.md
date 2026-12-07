# 0009 — Revisioned laboratory review and offline export

Status: accepted for the local synthetic-data pilot.

## Context

The viewer shows held findings alongside the original document. A reviewer needs to leave a decision with a reason and export reviewed results while the original machine extraction stays available for comparison.

## Decision

Append review decisions in the existing SQLite store, keyed to the run and a fingerprint of its findings artifact. Apply optimistic revision checks and handle a retry of the last identical write. Keep original findings and initial artifacts as the source record. Export by applying the current decisions to an in-memory copy and calling the existing offline mapper.

The pilot covers held laboratory findings. Approval requires a coded, numeric result with a supported unit and boxed evidence, and the only hold must be that the model alone grounded the result or that the text came from OCR. The reviewer records that they checked the evidence. Other reason codes retain their holds unless rejected. The viewer derives attachment names from the extraction fingerprint and review revision.

Editing the original artifact would make it harder to compare machine and reviewer decisions. A general review workflow and a shared reviewer identity system depend on the scope of a future pilot. The existing local operator model and timeline inputs are suitable for the current slice.

## Verification

The local API regression covers invalid approvals, retry, stale revisions, SQLite persistence, deterministic re-export, and the original artifact. Browser coverage verifies the review action and download flow with synthetic fixtures.
