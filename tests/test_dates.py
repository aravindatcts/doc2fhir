"""Tests for two-pass cross-page process_service_dates."""

from __future__ import annotations

from pathlib import Path

from doc2fhir_extract.dates import process_service_dates
from doc2fhir_extract.pdf import PageText
from doc2fhir_extract.pipeline import extract_document
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas


def _page(n: int, text: str) -> PageText:
    return PageText(page_number=n, width_pt=612.0, height_pt=792.0, rotation=0, text=text)


def test_process_service_dates_two_pass_propagation() -> None:
    pages = [
        _page(1, "Cover sheet with no date. Patient: Testpatient, Charlie"),
        _page(2, "LABORATORY RESULTS\nCollected: 2026-11-09 05:55\nLactate 4.6 mmol/L"),
        _page(3, "DOB: 1957-02-11\nPage 2 of labs (continued)\nPotassium 4.4 mmol/L"),
        _page(4, "Flowsheet continued\n08:00 HR 110"),
        _page(5, "PROGRESS NOTE\nDate of Service: 11/10/2026 09:00"),
        _page(6, "Progress note continued\nAssessment: improving"),
    ]

    resolved = process_service_dates(pages)
    assert resolved[1].service_date is None and resolved[1].source == "none"
    assert (resolved[2].service_date, resolved[2].source, resolved[2].anchored_from_page) == (
        "2026-11-09",
        "anchored",
        2,
    )
    # Page 3 only has DOB (ignored), so it inherits page 2's explicit date.
    assert (resolved[3].service_date, resolved[3].source, resolved[3].anchored_from_page) == (
        "2026-11-09",
        "propagated",
        2,
    )
    assert (resolved[4].service_date, resolved[4].source, resolved[4].anchored_from_page) == (
        "2026-11-09",
        "propagated",
        2,
    )
    # Page 5 introduces a new explicit date (MM/DD/YYYY normalized to ISO), which propagates to page 6.
    assert (resolved[5].service_date, resolved[5].source, resolved[5].anchored_from_page) == (
        "2026-11-10",
        "anchored",
        5,
    )
    assert (resolved[6].service_date, resolved[6].source, resolved[6].anchored_from_page) == (
        "2026-11-10",
        "propagated",
        5,
    )


def test_extract_document_with_service_date_propagation(tmp_path: Path) -> None:
    pdf = tmp_path / "multipage_labs.pdf"
    c = canvas.Canvas(str(pdf), pagesize=letter, invariant=1)
    c.drawString(72, 720, "Patient: Testpatient, Charlie   MRN: SYN-000999")
    c.drawString(72, 700, "LABORATORY RESULTS - 2026-11-09")
    c.drawString(72, 680, "Lactate 4.2 mmol/L at 05:55")
    c.showPage()
    c.drawString(72, 720, "LABORATORY RESULTS (continued)")
    c.drawString(72, 700, "Potassium 4.1 mmol/L at 06:00")
    c.showPage()
    c.save()

    doc = extract_document(pdf, extracted_at="2026-12-05T00:00:00Z", propagate_service_dates=True)
    k = next(f for f in doc.findings if f.label == "Potassium")
    assert k.effective_time == "2026-11-09T06:00:00"
    assert any(i.code == "service_date_propagated" and i.page == 2 for i in doc.issues)
