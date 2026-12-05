"""Synthetic documents and a hand-written answer key for spike S0. No real patient data.

Kept separate from the few-shot example (in run_spike.py), so the model is never shown the test text.
Each answer-key item names the exact text that must be covered, and the value if any.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

FOOTER = "SYNTHETIC TEST RECORD - NOT A MEDICAL RECORD"


@dataclass(frozen=True)
class Expected:
    cls: str  # lab | vital | diagnosis | medication | procedure
    text: str  # exact text on the page that the extraction must overlap
    value: str | None = None
    polarity: str = "affirmed"
    experiencer: str = "patient"


@dataclass(frozen=True)
class SpikeDoc:
    name: str
    pages: list[list[str]]
    expected: list[list[Expected]]  # per page


ED_NOTE = SpikeDoc(
    name="s0_ed_note",
    pages=[
        [
            "Patient: Spiketest, Bravo   MRN: SYN-S0-001   DOB: 1958-09-03",
            "EMERGENCY DEPARTMENT PROVIDER NOTE   Date of Service: 2026-10-14 22:10",
            "HPI: 67 year old with three days of productive cough and fever. Arrived by EMS",
            "confused and hypotensive. Denies chest pain. Wife reports poor oral intake.",
            "Exam: Heart rate of 122, blood pressure 82/48 mmHg, temperature 39.1 C,",
            "respiratory rate 28, oxygen saturation 88% on room air. Crackles right base.",
            "Initial lactate 4.6 mmol/L. WBC 21.3 K/uL. Creatinine 2.4 mg/dL.",
            "Chest x-ray shows right lower lobe consolidation.",
            "Social/Family: Former smoker. Father had colon cancer.",
        ],
        [
            "Patient: Spiketest, Bravo   MRN: SYN-S0-001",
            "ED Course: Received 30 mL/kg lactated Ringer's bolus. Ceftriaxone 2 g IV and",
            "azithromycin 500 mg IV given at 22:40. MAP remained 58 after fluids, so",
            "norepinephrine started at 0.08 mcg/kg/min via right internal jugular central line.",
            "Central line placement performed under ultrasound guidance without complication.",
            "Assessment: Septic shock secondary to community acquired pneumonia.",
            "No evidence of meningitis. Possible acute kidney injury, baseline unknown.",
            "Plan: Admit to ICU. Blood cultures x2 drawn before antibiotics.",
        ],
    ],
    expected=[
        [
            Expected("vital", "Heart rate of 122", "122"),
            Expected("vital", "blood pressure 82/48 mmHg", "82/48"),
            Expected("vital", "temperature 39.1 C", "39.1"),
            Expected("vital", "respiratory rate 28", "28"),
            Expected("vital", "oxygen saturation 88%", "88"),
            Expected("lab", "lactate 4.6 mmol/L", "4.6"),
            Expected("lab", "WBC 21.3 K/uL", "21.3"),
            Expected("lab", "Creatinine 2.4 mg/dL", "2.4"),
            Expected("diagnosis", "colon cancer", experiencer="family"),
        ],
        [
            Expected("medication", "Ceftriaxone 2 g IV"),
            Expected("medication", "azithromycin 500 mg IV"),
            Expected("medication", "norepinephrine"),
            Expected("vital", "MAP remained 58", "58"),
            Expected("procedure", "Central line placement"),
            Expected("diagnosis", "Septic shock"),
            Expected("diagnosis", "community acquired pneumonia"),
            Expected("diagnosis", "meningitis", polarity="negated"),
        ],
    ],
)

LAB_REPORT = SpikeDoc(
    name="s0_lab_report",
    pages=[
        [
            "Patient: Spiketest, Bravo   MRN: SYN-S0-001",
            "LABORATORY REPORT          Collected: 2026-10-15 04:30",
            "Test                 Result     Units      Flag   Reference",
            "Lactate              3.1        mmol/L     H      0.5-2.2",
            "Creatinine           2.1        mg/dL      H      0.6-1.3",
            "Total Bilirubin      2.3        mg/dL      H      0.2-1.2",
            "Platelets            96         K/uL       L      150-400",
            "Sodium               133        mmol/L     L      135-145",
            "Potassium            4.1        mmol/L            3.5-5.1",
            "Hemoglobin           10.2       g/dL       L      13.0-17.0",
            "Comment: Potassium corrected; previously reported 6.2 on a hemolyzed sample.",
        ],
    ],
    expected=[
        [
            Expected("lab", "Lactate              3.1", "3.1"),
            Expected("lab", "Creatinine           2.1", "2.1"),
            Expected("lab", "Total Bilirubin      2.3", "2.3"),
            Expected("lab", "Platelets            96", "96"),
            Expected("lab", "Sodium               133", "133"),
            Expected("lab", "Potassium            4.1", "4.1"),
            Expected("lab", "Hemoglobin           10.2", "10.2"),
        ],
    ],
)

PROGRESS_NOTE = SpikeDoc(
    name="s0_progress_note",
    pages=[
        [
            "Patient: Spiketest, Bravo   MRN: SYN-S0-001",
            "ICU PROGRESS NOTE   Hospital day 2   2026-10-15 09:00",
            "Overnight: remained on norepinephrine, now 0.04 mcg/kg/min. MAP 66.",
            "Lactate improved from 4.6 to 2.1 mmol/L. Creatinine 1.9 mg/dL, up from a",
            "reported baseline of 1.0. Platelets 88 K/uL. GCS 13, opens eyes to voice.",
            "Urine output 0.3 mL/kg/hr over the last 6 hours.",
            "Assessment and plan:",
            "1. Septic shock due to pneumonia, improving. Continue vancomycin 1.25 g IV q12h",
            "   and ceftriaxone 2 g IV daily.",
            "2. Acute kidney injury, likely prerenal from sepsis. Hold lisinopril.",
            "3. Rule out acute respiratory failure; on 4 L nasal cannula, SpO2 93%.",
            "4. No signs of disseminated intravascular coagulation.",
            "History of type 2 diabetes. Mother with heart failure.",
        ],
    ],
    expected=[
        [
            Expected("medication", "norepinephrine"),
            Expected("vital", "MAP 66", "66"),
            Expected("lab", "2.1 mmol/L", "2.1"),
            Expected("lab", "Creatinine 1.9 mg/dL", "1.9"),
            Expected("lab", "Platelets 88 K/uL", "88"),
            Expected("vital", "GCS 13", "13"),
            Expected("diagnosis", "Septic shock"),
            Expected("medication", "vancomycin 1.25 g IV"),
            Expected("medication", "ceftriaxone 2 g IV"),
            Expected("diagnosis", "Acute kidney injury"),
            Expected("vital", "SpO2 93%", "93"),
            Expected("diagnosis", "disseminated intravascular coagulation", polarity="negated"),
            Expected("diagnosis", "heart failure", experiencer="family"),
        ],
    ],
)

DOCUMENTS = [ED_NOTE, LAB_REPORT, PROGRESS_NOTE]


def build_pdf(doc: SpikeDoc, out_dir: Path) -> Path:
    path = out_dir / f"{doc.name}.pdf"
    c = canvas.Canvas(str(path), pagesize=letter, invariant=1)
    for lines in doc.pages:
        y = 740
        # Lab report uses a monospace font so the columns line up like a real printout.
        c.setFont("Courier" if doc is LAB_REPORT else "Helvetica", 10)
        for line in lines:
            c.drawString(50, y, line)
            y -= 16
        c.setFont("Helvetica", 7)
        c.drawString(50, 30, FOOTER)
        c.showPage()
    c.save()
    return path
