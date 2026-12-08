from __future__ import annotations

from pathlib import Path

import pytest
from doc2fhir_api.openapi import render_openapi
from doc2fhir_contracts import (
    AnswerKeyDocument,
    AnswerKeyItem,
    AnswerKeyMetadata,
    BBox,
    Channel,
    Citation,
    ConversionReport,
    ConversionSummary,
    EdgeCaseTag,
    FindingKind,
    FindingsDocument,
    FindingStatus,
    GroundingStatus,
    Issue,
    Severity,
    Stage,
    Tool,
    ValidationMessage,
)
from doc2fhir_contracts.schema import render
from doc2fhir_sofa.schema import SCHEMA_FILENAME as SOFA_SCHEMA_FILENAME
from doc2fhir_sofa.schema import render_sofa_schema
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[1]


def test_schema_files_are_up_to_date() -> None:
    for name, text in render().items():
        path = ROOT / "contracts" / name
        assert path.exists(), f"missing {path}; run: uv run python -m doc2fhir_contracts.schema contracts"
        assert path.read_text(encoding="utf-8") == text, (
            f"{name} is stale; run: uv run python -m doc2fhir_contracts.schema contracts"
        )
    sofa_schema_path = ROOT / "contracts" / SOFA_SCHEMA_FILENAME
    assert sofa_schema_path.exists(), (
        f"missing {sofa_schema_path}; run: uv run python -m doc2fhir_sofa.schema contracts"
    )
    assert sofa_schema_path.read_text(encoding="utf-8") == render_sofa_schema(), (
        f"{SOFA_SCHEMA_FILENAME} is stale; run: uv run python -m doc2fhir_sofa.schema contracts"
    )
    openapi_path = ROOT / "contracts" / "openapi.json"
    assert openapi_path.exists(), (
        f"missing {openapi_path}; run: uv run python -m doc2fhir_api.openapi contracts/openapi.json"
    )
    assert openapi_path.read_text(encoding="utf-8") == render_openapi(), (
        "contracts/openapi.json is stale; run: uv run python -m doc2fhir_api.openapi contracts/openapi.json"
    )


def test_findings_round_trip(findings_doc: FindingsDocument) -> None:
    again = FindingsDocument.model_validate_json(findings_doc.model_dump_json())
    assert again == findings_doc


def test_citation_rejects_bad_spans_and_boxes() -> None:
    ok: dict[str, object] = {
        "document_id": "a" * 64,
        "page": 1,
        "char_start": 0,
        "char_end": 3,
        "quote": "abc",
        "channel": Channel.RULES,
        "grounding_status": GroundingStatus.EXACT,
    }
    Citation.model_validate(ok)
    with pytest.raises(ValidationError):
        Citation.model_validate({**ok, "char_end": 0})
    with pytest.raises(ValidationError):
        Citation.model_validate({**ok, "document_id": "not-a-hash"})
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


def test_conversion_report_and_issue_constraints() -> None:
    summary = ConversionSummary(
        findings_total=1,
        findings_converted=1,
        findings_skipped=0,
        resources_total=2,
        resources_held_back=0,
        resources_loaded=2,
        validation_errors=0,
        validation_warnings=0,
    )
    ConversionReport(
        converter=Tool(name="doc2fhir-fhir", version="0.1.0"),
        converted_at="2026-01-01T00:00:00Z",
        document_id="a" * 64,
        validated=True,
        loaded=True,
        summary=summary,
    )
    with pytest.raises(ValidationError):
        ConversionReport(
            converter=Tool(name="doc2fhir-fhir", version="0.1.0"),
            converted_at="2026-01-01T00:00:00Z",
            document_id="not-a-sha256",
            validated=True,
            loaded=True,
            summary=summary,
        )

    with pytest.raises(ValidationError):
        ConversionSummary.model_validate({**summary.model_dump(), "findings_total": -1})

    Issue(severity=Severity.WARNING, stage=Stage.EXTRACT, code="x", message="ok", page=None)
    Issue(severity=Severity.WARNING, stage=Stage.EXTRACT, code="x", message="ok", page=1)
    with pytest.raises(ValidationError):
        Issue(severity=Severity.WARNING, stage=Stage.EXTRACT, code="x", message="bad", page=0)

    ValidationMessage(severity="warning", code="informational", diagnostics="ok")
    with pytest.raises(ValidationError):
        ValidationMessage.model_validate({"severity": "critical", "code": "invalid", "diagnostics": "bad"})
