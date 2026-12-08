"""Export SofaReport JSON Schema to contracts/sofa-report.schema.json.

Run: uv run python -m doc2fhir_sofa.schema contracts
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from doc2fhir_sofa.models import SofaReport

SCHEMA_FILENAME = "sofa-report.schema.json"


def render_sofa_schema() -> str:
    return json.dumps(SofaReport.model_json_schema(), indent=2, sort_keys=True) + "\n"


def main() -> None:
    out_dir = Path(sys.argv[1] if len(sys.argv) > 1 else "contracts")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / SCHEMA_FILENAME
    out_path.write_text(render_sofa_schema(), encoding="utf-8")
    print(f"wrote {out_path}")


if __name__ == "__main__":
    main()
