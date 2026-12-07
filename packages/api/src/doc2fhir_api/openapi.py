"""Export the FastAPI OpenAPI schema to `contracts/openapi.json` for contract-first drift checks.

Run: uv run python -m doc2fhir_api.openapi contracts/openapi.json
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from doc2fhir_api.bootstrap import create_app


def render_openapi() -> str:
    with tempfile.TemporaryDirectory() as tmp:
        app = create_app(sessions_dir=Path(tmp), fhir_base_url=None)
        schema = app.openapi()
    return json.dumps(schema, indent=2, sort_keys=True) + "\n"


def main() -> None:
    out_path = Path(sys.argv[1] if len(sys.argv) > 1 else "contracts/openapi.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render_openapi(), encoding="utf-8")
    print(f"wrote {out_path}")


if __name__ == "__main__":
    main()
