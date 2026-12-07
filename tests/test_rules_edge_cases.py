"""Regression tests for the gaps found on the 3-day synthetic chart: wrong values must never be accepted,
and every doubtful one is flagged with a reason (decisions 0002, 0003)."""

from __future__ import annotations

from pathlib import Path

import pytest
from doc2fhir_contracts import Experiencer, Finding, FindingsDocument, FindingStatus, Polarity
from doc2fhir_extract.context import datetime_without_year, detect_context, find_datetime, to_iso_date
from doc2fhir_extract.pdf import PageText
from doc2fhir_extract.pipeline import extract_document
from doc2fhir_fhir import citations as cz
from doc2fhir_fhir.mapper import map_findings

from tests.fixtures import build_edge_case_pdf


@pytest.fixture(scope="module")
def edge_doc(tmp_path_factory: pytest.TempPathFactory) -> FindingsDocument:
    pdf = build_edge_case_pdf(tmp_path_factory.mktemp("edge") / "edge.pdf")
    return extract_document(pdf, extracted_at="2026-12-05T00:00:00Z")


def _one(doc: FindingsDocument, quote: str, page: int | None = None) -> Finding:
    hits = [
        f
        for f in doc.findings
        if f.citations[0].quote == quote and (page is None or f.citations[0].page == page)
    ]
    assert len(hits) == 1, f"{quote!r}: {[(f.citations[0].quote, f.citations[0].page) for f in hits]}"
    return hits[0]


def test_range_is_not_cut_down_to_a_value(edge_doc: FindingsDocument) -> None:
    quotes = {f.citations[0].quote for f in edge_doc.findings}
    assert "SpO2 9" not in quotes and "SpO2 92" not in quotes
    assert any(
        i.code == "value_range_not_extracted" and "SpO2 92-96 %" in i.message and i.page == 1
        for i in edge_doc.issues
    )


@pytest.mark.parametrize("quote", ["MAP 65", "SpO2 92 %"])
def test_goal_or_target_is_flagged(edge_doc: FindingsDocument, quote: str) -> None:
    f = _one(edge_doc, quote)
    assert (f.status, f.status_reason) == (FindingStatus.NEEDS_REVIEW, "target_or_threshold_mention")


def test_baseline_value_is_flagged_as_historical(edge_doc: FindingsDocument) -> None:
    f = _one(edge_doc, "creatinine 0.9 mg/dL")
    assert (f.status, f.status_reason) == (FindingStatus.NEEDS_REVIEW, "historical_value")


def test_bare_historical_year_holds_only_the_past_diagnosis(tmp_path: Path) -> None:
    from reportlab.pdfgen.canvas import Canvas

    pdf = tmp_path / "diagnoses.pdf"
    canvas = Canvas(str(pdf))
    canvas.drawString(50, 720, "MRN: SYN-23")
    canvas.drawString(50, 700, "Pneumonia in 2019. Pneumonia is present today.")
    canvas.save()
    doc = extract_document(pdf)
    past, present = [f for f in doc.findings if f.label == "Pneumonia"]
    assert (past.status, past.status_reason) == (FindingStatus.NEEDS_REVIEW, "historical_mention")
    assert present.status is FindingStatus.ACCEPTED
    assert [
        entry.finding_id
        for entry in map_findings(doc).entries
        if entry.resource["resourceType"] == "Condition"
    ] == [present.finding_id]


def test_dated_vitals_flowsheet_keeps_column_and_row_evidence(tmp_path: Path) -> None:
    from reportlab.pdfgen.canvas import Canvas

    pdf = tmp_path / "flowsheet.pdf"
    canvas = Canvas(str(pdf))
    for y, line in enumerate(
        (
            "MRN: SYN-23",
            "ICU FLOWSHEET - VITAL SIGNS - 11/09/2026",
            "Time HR BP (mmHg) MAP RR Temp C SpO2 % O2 device GCS UOP mL/h",
            "----- --- --------- --- -- ------ ------ --------- --- --------",
            "06:00 120 85/45 58 28 39.1 93 NC 4L 13 20",
            "07:00 122 85/48 60 27 39.0 NC 4L 13 15",
        )
    ):
        canvas.drawString(50, 720 - y * 20, line)
    canvas.save()
    doc = extract_document(pdf)
    assert {f.value for f in doc.findings} == {120, 85, 45, 58, 28, 39.1, 93, 13}
    assert len(doc.findings) == 8
    assert all(f.effective_time == "2026-11-09T06:00:00" for f in doc.findings)
    temp = next(f for f in doc.findings if f.value == 39.1)
    assert temp.unit_ucum == "Cel"
    assert [c.quote for c in temp.citations] == ["39.1", "Temp C", "06:00", "11/09/2026"]
    assert all(c.bboxes for c in temp.citations)
    assert any(issue.code == "flowsheet_row_not_parsed" for issue in doc.issues)


def test_hemolyzed_result_is_flagged_but_not_hemolyzed_redraw_is_accepted(edge_doc: FindingsDocument) -> None:
    bad = _one(edge_doc, "Potassium 6.4 mmol/L")
    assert (bad.status, bad.status_reason) == (FindingStatus.NEEDS_REVIEW, "specimen_quality:hemolyzed")
    assert bad.effective_time == "2026-11-09T23:00:00"
    redraw = _one(edge_doc, "Potassium 4.4 mmol/L")
    assert redraw.status is FindingStatus.ACCEPTED
    assert redraw.effective_time == "2026-11-09T23:40:00"
    assert redraw.attributes["effective_time_source"] == "stated"


def test_negated_qualified_term_is_flagged_and_conflict_reported(edge_doc: FindingsDocument) -> None:
    neg = _one(edge_doc, "pneumonia")
    assert neg.polarity is Polarity.NEGATED
    assert (neg.status, neg.status_reason) == (FindingStatus.NEEDS_REVIEW, "qualified_term_negated")
    assert neg.attributes["qualifier"] == "MRSA"
    pos = _one(edge_doc, "Pneumonia")
    assert pos.polarity is Polarity.AFFIRMED and pos.status is FindingStatus.ACCEPTED
    (issue,) = [i for i in edge_doc.issues if i.code == "polarity_conflict_in_document"]
    assert issue.finding_id == neg.finding_id and pos.finding_id in issue.message


def test_unit_on_the_next_line_is_used(edge_doc: FindingsDocument) -> None:
    f = next(f for f in edge_doc.findings if f.citations[0].quote.startswith("Potassium 4.1"))
    assert (f.unit, f.unit_ucum, f.status) == ("mmol/L", "mmol/L", FindingStatus.ACCEPTED)
    assert f.citations[0].quote.replace("\r", "").replace("\n", " ") == "Potassium 4.1 mmol/L"
    assert len(f.citations[0].bboxes) >= 2  # words on both lines


def test_value_under_a_note_header_is_marked_note_time(edge_doc: FindingsDocument) -> None:
    hr = _one(edge_doc, "HR 96")
    assert hr.status is FindingStatus.ACCEPTED
    assert hr.effective_time == "2026-11-10T06:30:00"
    assert hr.attributes["effective_time_source"] == "note"
    obs = next(
        e.resource for e in map_findings(edge_doc).entries if e.resource["id"] == f"d2f-{hr.finding_id}"
    )
    assert {"system": cz.TAG_EFFECTIVE_TIME_SOURCE, "code": "note"} in obs["meta"]["tag"]


def test_time_only_takes_the_page_date(edge_doc: FindingsDocument) -> None:
    f = _one(edge_doc, "Lactate 1.4 mmol/L")
    assert f.effective_time == "2026-11-10T06:00:00"
    assert f.attributes["effective_time_source"] == "page_date"


def test_time_later_than_the_note_is_not_given_a_date(edge_doc: FindingsDocument) -> None:
    f = _one(edge_doc, "Lactate 2.6 mmol/L")
    assert (f.status, f.status_reason) == (FindingStatus.NEEDS_REVIEW, "ambiguous_date_for_stated_time")
    assert f.effective_time is None and f.attributes["stated_time"] == "23:00"


def test_month_day_time_takes_the_year_from_the_page(edge_doc: FindingsDocument) -> None:
    f = _one(edge_doc, "Glucose 131 mg/dL")
    assert f.effective_time == "2026-11-10T05:00:00"


def test_date_of_birth_never_dates_a_finding(edge_doc: FindingsDocument) -> None:
    hr = _one(edge_doc, "HR 126", page=3)
    assert hr.effective_time is None
    assert hr.attributes == {"stated_time": "04:44"}
    assert any(i.code == "missing_effective_time" and i.finding_id == hr.finding_id for i in edge_doc.issues)


def test_edge_pdf_quotes_match_page_text(edge_doc: FindingsDocument) -> None:
    for f in edge_doc.findings:
        c = f.citations[0]
        assert c.char_end - c.char_start == len(c.quote) and c.bboxes


def test_lookback_stays_inside_the_list_item(edge_doc: FindingsDocument) -> None:
    # "(baseline 0.9 mg/dL in 08/2026)" belongs to creatinine; it must not flag the next item.
    assert _one(edge_doc, "Creatinine 1.9 mg/dL").status is FindingStatus.ACCEPTED
    assert _one(edge_doc, "Total Bilirubin 2.1 mg/dL").status is FindingStatus.ACCEPTED


def test_partial_date_in_a_sentence_does_not_date_later_lines(edge_doc: FindingsDocument) -> None:
    # "Afebrile since 11/09 12:00." is narrative, not a header: the next line keeps the note's time.
    f = _one(edge_doc, "Sodium 140 mmol/L")
    assert f.effective_time == "2026-11-10T06:30:00"
    assert f.attributes["effective_time_source"] == "note"


def test_time_belongs_to_its_own_sentence_only_when_unique(edge_doc: FindingsDocument) -> None:
    # Two times in one sentence: which one belongs to which value is not certain, so neither is used.
    for quote in ("MAP 58", "MAP 66"):
        f = _one(edge_doc, quote)
        assert f.effective_time == "2026-11-10T06:30:00"
        assert f.attributes["effective_time_source"] == "note"


def test_a_time_ends_its_sentence(edge_doc: FindingsDocument) -> None:
    # "at 05:15." ends the sentence (a '.' after a digit is not a decimal point unless a digit follows).
    temp = _one(edge_doc, "Temp 38.1 C")
    assert (temp.effective_time, temp.attributes["effective_time_source"]) == (
        "2026-11-10T05:15:00",
        "page_date",
    )
    lactate = _one(edge_doc, "Lactate 1.2 mmol/L")
    assert (lactate.effective_time, lactate.attributes["effective_time_source"]) == (
        "2026-11-10T06:30:00",
        "note",
    )


def test_family_history_does_not_cross_sentence_boundary() -> None:
    text = "Mother had diabetes. Patient presents with sepsis."
    page = PageText(page_number=1, width_pt=612.0, height_pt=792.0, rotation=0, text=text)
    dm_start = text.index("diabetes")
    sep_start = text.index("sepsis")
    assert detect_context(page, dm_start, dm_start + len("diabetes")).experiencer is Experiencer.FAMILY
    assert detect_context(page, sep_start, sep_start + len("sepsis")).experiencer is Experiencer.PATIENT


def test_invalid_datetimes_are_ignored_without_crashing() -> None:
    assert find_datetime("13/45/2026 25:99") is None
    assert to_iso_date("2026-02-31") is None
    assert datetime_without_year("02/31 12:00", 2026) is None
    assert find_datetime("code 99/99/2026 99:99 Collected 2026-11-10 06:15") == "2026-11-10T06:15:00"
