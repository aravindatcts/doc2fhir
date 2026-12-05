"""Small synthetic test PDFs (no real patient data). Built with reportlab at test time."""

from __future__ import annotations

from pathlib import Path

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

FOOTER = "SYNTHETIC TEST RECORD - NOT A MEDICAL RECORD"

PAGE_1 = [
    "Patient: Testpatient, Alpha   MRN: SYN-000123   DOB: 1961-04-17",
    "EMERGENCY DEPARTMENT PROVIDER NOTE",
    "Date of Service: 2026-11-02 05:40",
    "Vitals: BP 84/50 mmHg  HR 118  RR 26  Temp 38.9 C  SpO2 89 %",
    "Assessment: Septic shock secondary to pneumonia.",
    "No evidence of acute kidney injury.",
    "Family history: mother with sepsis.",
    "History of pneumonia in 2019.",
]
PAGE_2 = [
    "Patient: Testpatient, Alpha   MRN: SYN-000123",
    "LABORATORY RESULTS",
    "Collected: 2026-11-02 06:15",
    "Lactate 4.2 mmol/L  H   Ref 0.5-2.2",
    "Creatinine 1.1 mg/dL     Ref 0.6-1.3",
    "Platelets 96 K/uL  L",
    "WBC 18.4 K/uL  H",
    "Total Bilirubin 1.9 mg/dL  H",
    "Glucose 142",
]


def _page(c: canvas.Canvas, lines: list[str]) -> None:
    y = 740
    for line in lines:
        c.drawString(60, y, line)
        y -= 20
    c.setFont("Helvetica", 7)
    c.drawString(60, 30, FOOTER)
    c.setFont("Helvetica", 12)
    c.showPage()


def build_sample_pdf(path: Path, *, blank_last_page: bool = False) -> Path:
    c = canvas.Canvas(str(path), pagesize=letter, invariant=1)  # invariant=1 -> deterministic bytes
    c.setTitle("Synthetic test record")
    c.setFont("Helvetica", 12)
    _page(c, PAGE_1)
    _page(c, PAGE_2)
    if blank_last_page:
        c.showPage()
    c.save()
    return path


def build_rotated_pdf(path: Path) -> Path:
    c = canvas.Canvas(str(path), pagesize=letter, invariant=1)
    c.setFont("Helvetica", 12)
    _page(c, PAGE_2)
    c.save()
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(str(path))
    doc[0].set_rotation(90)
    doc.save(str(path) + ".tmp")
    doc.close()
    Path(str(path) + ".tmp").replace(path)
    return path
