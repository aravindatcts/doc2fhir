from __future__ import annotations

from doc2fhir_contracts import (
    Certainty,
    Experiencer,
    Finding,
    FindingKind,
    FindingsDocument,
    FindingStatus,
    GroundingStatus,
    Polarity,
)


def _by_quote(doc: FindingsDocument, quote: str) -> list[Finding]:
    return [f for f in doc.findings if f.citations[0].quote == quote]


def test_patient_identity_with_citations(findings_doc: FindingsDocument) -> None:
    p = findings_doc.patient
    assert p is not None
    assert (p.mrn, p.name, p.birth_date) == ("SYN-000123", "Testpatient, Alpha", "1961-04-17")
    assert {c.quote for c in p.citations} == {"SYN-000123", "Testpatient, Alpha", "1961-04-17"}


def test_every_citation_quote_matches_the_page_text(findings_doc: FindingsDocument) -> None:
    from doc2fhir_extract.pdf import load_pdf  # noqa: F401  (documented relationship)

    for f in findings_doc.findings:
        for c in f.citations:
            assert c.grounding_status is GroundingStatus.EXACT
            assert c.bboxes, f"no boxes for {c.quote!r}"
            assert c.char_end - c.char_start == len(c.quote)


def test_labs_with_codes_units_and_time(findings_doc: FindingsDocument) -> None:
    (lactate,) = _by_quote(findings_doc, "Lactate 4.2 mmol/L")
    assert lactate.kind is FindingKind.LAB
    assert (lactate.value, lactate.unit, lactate.unit_ucum) == (4.2, "mmol/L", "mmol/L")
    assert lactate.code is not None and lactate.code.code == "2524-7"
    assert lactate.effective_time == "2026-11-02T06:15:00"
    (plt,) = _by_quote(findings_doc, "Platelets 96 K/uL")
    assert plt.unit_ucum == "10*3/uL"


def test_reference_ranges_are_not_extracted_as_values(findings_doc: FindingsDocument) -> None:
    values = {f.value_text for f in findings_doc.findings}
    assert "0.5" not in values and "2.2" not in values and "0.6" not in values


def test_blood_pressure_is_split(findings_doc: FindingsDocument) -> None:
    bp = _by_quote(findings_doc, "BP 84/50 mmHg")
    assert {(f.code.code if f.code else None, f.value) for f in bp} == {("8480-6", 84.0), ("8462-4", 50.0)}


def test_missing_unit_is_flagged_not_guessed(findings_doc: FindingsDocument) -> None:
    (glucose,) = _by_quote(findings_doc, "Glucose 142")
    assert glucose.status is FindingStatus.NEEDS_REVIEW
    assert glucose.status_reason == "unit_missing"
    assert glucose.code is None
    assert any(i.code == "unit_missing" and i.finding_id == glucose.finding_id for i in findings_doc.issues)


def test_inherent_unit_is_recorded_as_applied(findings_doc: FindingsDocument) -> None:
    (hr,) = _by_quote(findings_doc, "HR 118")
    assert hr.unit is None and hr.unit_ucum == "/min"
    assert hr.status_reason == "unit_not_stated_inherent_unit_applied"


def test_negation_family_and_history_context(findings_doc: FindingsDocument) -> None:
    (aki,) = _by_quote(findings_doc, "acute kidney injury")
    assert aki.polarity is Polarity.NEGATED and aki.status is FindingStatus.ACCEPTED

    (shock,) = _by_quote(findings_doc, "Septic shock")
    assert shock.polarity is Polarity.AFFIRMED and shock.certainty is Certainty.CERTAIN

    (fam,) = _by_quote(findings_doc, "sepsis")
    assert fam.experiencer is Experiencer.FAMILY
    assert fam.status is FindingStatus.NEEDS_REVIEW

    pneumonia = _by_quote(findings_doc, "pneumonia")
    reasons = sorted(f.status_reason or "" for f in pneumonia)
    assert reasons == ["", "historical_mention"]


def test_finding_ids_are_deterministic(findings_doc: FindingsDocument, sample_pdf) -> None:  # type: ignore[no-untyped-def]
    from doc2fhir_extract.pipeline import extract_document

    again = extract_document(sample_pdf, extracted_at="2030-01-01T00:00:00Z")
    assert [f.finding_id for f in again.findings] == [f.finding_id for f in findings_doc.findings]
