# 0004: Apache-2.0, pypdfium2, one repo with three packages

Status: accepted (2026-12-05)

## Decision
- **License: Apache-2.0.** PyMuPDF (AGPL) is therefore not used. pypdfium2 (Apache-2.0 / BSD-3) provides the
  page text with per-character boxes and page rendering.
- **One repo for now** (uv workspace), split later if needed:
  - `doc2fhir-contracts`: the versioned data shapes and JSON Schemas;
  - `doc2fhir-extract`: PDF to findings;
  - `doc2fhir-fhir`: findings to FHIR.
- **Package boundary:** `extract` and `fhir` don't import each other; both depend only on `contracts`.
  import-linter enforces this in CI, so splitting into separate repos later is a file move.
- **Libraries with CLIs, not services.** The orchestration layer will be built separately and calls these
  packages.

## Local environment note
On this machine the Desktop folder is synced by iCloud, which marks files hidden. Python skips hidden
`.pth` files, which breaks editable installs. The virtual environment therefore lives at
`~/.venvs/doc2fhir`, and `.venv` is a symlink to it.
