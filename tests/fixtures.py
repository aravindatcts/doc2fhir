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


# Edge cases found on the 3-day synthetic chart (scripts/make_chart.py). One line per case, so a test can
# name the exact quote. Page 1 is a note, page 2 a lab report, page 3 an EMS sheet with no date at all.
EDGE_NOTE = [
    "Patient: Testpatient, Delta   MRN: SYN-000789   DOB: 1970-01-01",
    "PROGRESS NOTE",
    "Date of Service: 2026-11-10 06:30",
    "Vitals: HR 96  SpO2 92-96 % on 2 L.",
    "Plan: goal MAP 65 or more. Keep SpO2 92 % or more.",
    "Baseline creatinine 0.9 mg/dL (08/2026).",
    "Labs today: Sodium 138 mmol/L, Potassium 4.1",
    "mmol/L, Glucose 128 mg/dL.",
    "Lactate 1.4 mmol/L at 06:00.",
    "Lactate 2.6 mmol/L at 23:00 per night team.",
    "Assessment: Pneumonia, improving.",
    "Ruled out: meningitis, MRSA pneumonia.",
    "Labs: Creatinine 1.9 mg/dL (baseline 0.9 mg/dL in 08/2026), Total Bilirubin 2.1 mg/dL.",
    "Afebrile since 11/09 12:00.",
    "Sodium 140 mmol/L.",
    "MAP 58 at 05:50, then MAP 66 at 06:20 after fluids.",
    "Temp 38.1 C at 05:15. Lactate 1.2 mmol/L.",
]
EDGE_LABS = [
    "Patient: Testpatient, Delta   MRN: SYN-000789",
    "LABORATORY RESULTS - 2026-11-09",
    "Collected: 2026-11-09 23:00",
    "Potassium 6.4 mmol/L  H  Ref 3.5-5.1  HEMOLYZED - redraw requested",
    "Collected: 2026-11-09 23:40",
    "Potassium 4.4 mmol/L     Ref 3.5-5.1  redraw, not hemolyzed",
    "11/10 05:00  Glucose 131 mg/dL",
]
EDGE_EMS = [
    "Patient: Testpatient, Delta   MRN: SYN-000789   DOB: 1970-01-01",
    "EMS RUN SHEET",
    "04:44  HR 126  RR 30",
]


def build_edge_case_pdf(path: Path) -> Path:
    c = canvas.Canvas(str(path), pagesize=letter, invariant=1)
    c.setTitle("Synthetic edge-case record")
    c.setFont("Helvetica", 12)
    for lines in (EDGE_NOTE, EDGE_LABS, EDGE_EMS):
        _page(c, lines)
    c.save()
    return path
