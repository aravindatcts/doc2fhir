from __future__ import annotations

from pathlib import Path

import pytest
from doc2fhir_contracts import (
    AnswerKeyDocument,
    AnswerKeyItem,
    AnswerKeyMetadata,
    BBox,
    Channel,
    Citation,
    EdgeCaseTag,
    FindingKind,
    FindingsDocument,
    FindingStatus,
    GroundingStatus,
)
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


def test_answer_key_round_trip_and_forbids_extra() -> None:
    doc = AnswerKeyDocument(
        metadata=AnswerKeyMetadata(
            document_id="b" * 64,
            filename="chart.pdf",
            days=3,
            seed=42,
            page_count=20,
            patient_mrn="SYN-000456",
            patient_name="Testpatient, Charlie",
            patient_birth_date="1957-02-11",
            encounter_id="SYN-ENC-7781",
        ),
        items=[
            AnswerKeyItem(
                item_id="ak-0001",
                kind=FindingKind.LAB,
                label="Potassium",
                code="2823-3",
                value=6.4,
                unit="mmol/L",
                effective_time="2026-11-09T23:00:00",
                expected_status=FindingStatus.NEEDS_REVIEW,
                page=5,
                quote="Potassium 6.4 mmol/L",
                edge_case=EdgeCaseTag.HEMOLYZED_SPECIMEN,
            )
        ],
    )
    again = AnswerKeyDocument.model_validate_json(doc.model_dump_json())
    assert again == doc

    with pytest.raises(ValidationError):
        AnswerKeyDocument.model_validate({**doc.model_dump(), "unexpected": True})
    with pytest.raises(ValidationError):
        AnswerKeyItem(
            item_id="ak-bad",
            kind=FindingKind.LAB,
            label="Lactate",
            page=0,
            quote="Lactate 2.0 mmol/L",
        )
