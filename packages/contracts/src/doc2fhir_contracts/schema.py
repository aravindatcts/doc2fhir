"""Export the contracts as JSON Schema files (contracts/*.schema.json).

Run: uv run python -m doc2fhir_contracts.schema contracts/
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from pydantic import BaseModel

from doc2fhir_contracts.models import AnswerKeyDocument, ConversionReport, FindingsDocument

SCHEMAS: dict[str, type[BaseModel]] = {
    "findings.schema.json": FindingsDocument,
    "conversion-report.schema.json": ConversionReport,
    "answer-key.schema.json": AnswerKeyDocument,
}


def render() -> dict[str, str]:
    return {
        name: json.dumps(model.model_json_schema(), indent=2, sort_keys=True) + "\n"
        for name, model in SCHEMAS.items()
    }


def main() -> None:
    out_dir = Path(sys.argv[1] if len(sys.argv) > 1 else "contracts")
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, text in render().items():
        (out_dir / name).write_text(text, encoding="utf-8")
        print(f"wrote {out_dir / name}")


if __name__ == "__main__":
    main()
