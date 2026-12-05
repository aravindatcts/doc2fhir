from __future__ import annotations

from pathlib import Path

import pytest
from doc2fhir_contracts import BBox, Channel, Citation, FindingsDocument, GroundingStatus
from doc2fhir_contracts.schema import render
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[1]


def test_schema_files_are_up_to_date() -> None:
    for name, text in render().items():
        path = ROOT / "contracts" / name
        assert path.exists(), f"missing {path}; run: uv run python -m doc2fhir_contracts.schema contracts"
        assert path.read_text() == text, (
            f"{name} is stale; run: uv run python -m doc2fhir_contracts.schema contracts"
        )


def test_findings_round_trip(findings_doc: FindingsDocument) -> None:
    again = FindingsDocument.model_validate_json(findings_doc.model_dump_json())
    assert again == findings_doc


def test_citation_rejects_bad_spans_and_boxes() -> None:
    ok = dict(
        document_id="a" * 64,
        page=1,
        char_start=0,
        char_end=3,
        quote="abc",
        channel=Channel.RULES,
        grounding_status=GroundingStatus.EXACT,
    )
    Citation(**ok)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        Citation(**{**ok, "char_end": 0})  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        Citation(**{**ok, "document_id": "not-a-hash"})  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        BBox(x0=0.5, y0=0.1, x1=0.2, y1=0.3)
