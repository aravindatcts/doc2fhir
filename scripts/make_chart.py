"""Generate a deterministic synthetic multi-day clinical chart PDF and paired answer-key.json.

No real patient data or PHI.

Default (`--days 3 --seed 42`) produces a 3-day ICU sepsis admission (~24+ pages) told through
overlapping timelines: EMS run sheet, ED course, ICU vitals flowsheets, serial labs, microbiology,
imaging, MAR, nursing shift notes, physician notes, nephrology consult, and transfer summary.
Increasing `--days` (e.g., `--days 18`) appends coherent floor/recovery days and scales past 100 pages.

Usage:
    uv run python scripts/make_chart.py
    uv run python scripts/make_chart.py --days 18 --seed 42 -o samples/chart_18day_sepsis.pdf
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from _chart_models import (  # noqa: E402
    ARRIVAL,
    ENCOUNTER_ID,
    HEMOLYZED_DRAW,
    K_REDRAW,
    K_REDRAW_VALUE,
    NE,
    PATIENT_DOB,
    PATIENT_MRN,
    PATIENT_NAME,
    WEIGHT_KG,
    ChartData,
    Doc,
    MarEntry,
    Page,
    PendingAnswer,
    at,
    flowsheet_row,
    flowsheet_row_items,
    generate_chart_data,
    hm,
    iso,
    lab,
    lab_line,
    mar_item,
    mar_row,
    paginate,
    recovery_lab_report,
    recovery_mar_page,
    recovery_nursing_note,
    recovery_progress_note,
    recovery_vitals_page,
    render,
    us,
    vital,
    vitals_sentence,
    vitals_sentence_items,
)
from doc2fhir_contracts import (  # noqa: E402
    AnswerKeyDocument,
    AnswerKeyItem,
    AnswerKeyMetadata,
    Certainty,
    EdgeCaseTag,
    Experiencer,
    FindingKind,
    FindingStatus,
    Polarity,
)
from doc2fhir_extract.catalog import DIAGNOSES  # noqa: E402

DEFAULT_OUT = ROOT / "samples" / "chart_3day_sepsis.pdf"


# ---------------------------------------------------------------------------------------------------
# Documents (Days 1-3 ICU sepsis admission)
# ---------------------------------------------------------------------------------------------------
def face_sheet(data: ChartData) -> Doc:
    d = Doc("FACE SHEET AND ENCOUNTER TIMELINE")
    transfer_day = min(3, data.days)
    d.p(
        f"Name: {PATIENT_NAME}    Sex: M    DOB: {PATIENT_DOB} (age 69)",
        f"MRN: {PATIENT_MRN}    Encounter: {ENCOUNTER_ID}    Admit type: Emergency",
        f"Arrival: {us(at(1, '04:58'))} (ED)    ICU admit: {us(at(1, '07:20'))}    "
        f"ICU transfer out: {us(at(transfer_day, '14:15'))}",
        f"Weight: {WEIGHT_KG} kg    Height: 178 cm    Allergies: Sulfa (rash)    Code status: Full code",
        "Attending (ICU): Dr. B. Example    ED physician: Dr. A. Placeholder    Nephrology: Dr. H. Synthetic",
    )
    d.annotate(
        PendingAnswer(
            kind=FindingKind.ENCOUNTER,
            label="ICU transfer out",
            value="transfer_out",
            effective_time=iso(at(transfer_day, "14:15")),
            quote=f"ICU transfer out: {us(at(transfer_day, '14:15'))}",
        )
    )
    d.gap().h("Encounter timeline (key events, all times local)")
    events = [
        (at(1, "04:31"), "EMS dispatched to residence for altered mental status"),
        (at(1, "04:58"), "Arrival in Emergency Department by EMS"),
        (at(1, "05:40"), "ED provider evaluation; sepsis alert called"),
        (at(1, "05:55"), "First lactate drawn (resulted 06:12)"),
        (at(1, "05:58"), "Blood cultures x2 drawn before antibiotics"),
        (at(1, "06:10"), "First antibiotic dose (vancomycin), piperacillin-tazobactam at 06:20"),
        (at(1, "06:30"), "Norepinephrine started for MAP below 65 after fluids"),
        (at(1, "07:20"), "Admitted to Medical ICU, bed 12"),
        (at(1, "07:45"), "Right internal jugular central venous catheter placed"),
        (at(1, "09:00"), "Norepinephrine peak dose 0.12 mcg/kg/min"),
        (at(1, "11:00"), "Repeat lactate peaks; creatinine rising"),
        (at(1, "23:00"), "Potassium reported high on hemolyzed specimen; redraw normal at 23:40"),
        (at(2, "03:12"), "Blood culture preliminary: gram-positive cocci in pairs and chains"),
        (at(2, "10:30"), "Vancomycin discontinued (MRSA nares PCR negative, AKI)"),
        (at(2, "11:30"), "Nephrology consult"),
        (at(2, "15:00"), "Norepinephrine off"),
        (at(2, "16:45"), "Blood culture identified: Streptococcus pneumoniae"),
        (at(2, "22:30"), "Antibiotics narrowed to ceftriaxone"),
        (at(3, "09:30"), "Final susceptibilities reported"),
        (at(3, "14:15"), "Transferred to medical floor, room 5W-08"),
    ]
    cutoff = ARRIVAL.date() + timedelta(days=data.days - 1)
    for t, e in events:
        if t.date() <= cutoff:
            d.m(f"{us(t)}  {e}")
            # stated moves: arrival, admission and transfer are encounter events (the face-sheet fields
            # "Arrival:" and "ICU admit:" state the same events and are cited with them)
            for verb, event in (
                ("Arrival in", "arrival"),
                ("Admitted to", "admission"),
                ("Transferred to", "transfer"),
            ):
                if e.startswith(verb):
                    phrase = e.removesuffix(" by EMS")
                    d.annotate(
                        PendingAnswer(
                            kind=FindingKind.ENCOUNTER,
                            label=phrase,
                            value=event,
                            effective_time=iso(t),
                            quote=phrase,
                        )
                    )
            if "MAP below 65" in e:
                d.annotate(
                    vital(
                        "MAP",
                        65,
                        "MAP below 65",
                        status=FindingStatus.NEEDS_REVIEW,
                        edge=EdgeCaseTag.TARGET_OR_THRESHOLD,
                    )
                )
    d.gap().h("Problem list at transfer")
    d.p(
        "1. Septic shock due to pneumococcal pneumonia with bacteremia - resolved shock, on ceftriaxone.",
        "2. Acute kidney injury - improving.",
        "3. Acute hypoxic respiratory failure - resolving, on room air.",
        "4. Type 2 diabetes mellitus.  5. Hypertension (home lisinopril on hold).",
    )
    return d


def ems_run_sheet() -> Doc:
    d = Doc("EMS PATIENT CARE REPORT")
    d.p("Agency: Synthetic County EMS Medic 4    Incident: SYN-EMS-30917")
    d.h("Times")
    d.m(
        "Dispatched   04:31      En route   04:32      On scene   04:40",
        "Pt contact   04:42      Depart     04:49      At dest    04:58",
    )
    d.h("Narrative")
    d.p(
        "Called by spouse for confusion that worsened overnight. Patient found sitting on the edge of the bed, "
        "warm to touch, oriented to person only. Spouse reports cough with yellow sputum for 3 days and "
        "chills since yesterday. No falls, no trauma. Denies chest pain when asked.",
    )
    d.h("Vitals (EMS)")
    d.m(
        "04:44  BP 82/48 mmHg  HR 126  RR 30  SpO2 86 % RA  Temp 102.6 F  BGL 228 mg/dL  GCS 13",
    ).annotate(
        PendingAnswer(
            kind=FindingKind.VITAL,
            label="Temp",
            code="8310-5",
            value=102.6,
            unit="F",
            quote="Temp 102.6 F",
            edge_case=EdgeCaseTag.UNIT_F_VS_C,
        ),
        PendingAnswer(
            kind=FindingKind.VITAL,
            label="HR",
            code="8867-4",
            value=126,
            unit="/min",
            quote="HR 126",
        ),
        vital("BP", "82/48", "BP 82/48 mmHg"),
        vital("RR", 30, "RR 30"),
        vital("SpO2", 86, "SpO2 86 %"),
        vital("GCS", 13, "GCS 13"),
    )
    d.m("04:55  BP 86/50 mmHg  HR 122  RR 28  SpO2 91 % NC 4L").annotate(
        vital("BP", "86/50", "BP 86/50 mmHg"),
        vital("HR", 122, "HR 122"),
        vital("RR", 28, "RR 28"),
        vital("SpO2", 91, "SpO2 91 %"),
    )
    d.h("Treatment")
    d.p(
        "Oxygen by nasal cannula 4 L/min at 04:47. 18 g IV left antecubital at 04:50. Normal saline 500 mL "
        "started at 04:51, approximately 300 mL infused before arrival. Report given to ED RN D. Sample.",
    )
    return d


def ed_note(data: ChartData) -> Doc:
    v = data.vit(1, "05:00")
    d = Doc("EMERGENCY DEPARTMENT PROVIDER NOTE")
    d.p(f"Date of Service: {us(at(1, '05:40'))}    Provider: Dr. A. Placeholder").annotate(
        PendingAnswer(
            kind=FindingKind.DIAGNOSIS,
            label="Date format US MM/DD/YYYY",
            quote=f"Date of Service: {us(at(1, '05:40'))}",
            expected_status=FindingStatus.NEEDS_REVIEW,
            edge_case=EdgeCaseTag.MIXED_DATE_FORMAT,
        )
    )
    d.h("History of present illness")
    d.p(
        "69 year old man with hypertension and type 2 diabetes brought by EMS with 3 days of productive cough, "
        "fevers, and new confusion overnight. Spouse reports decreased oral intake and very little urine "
        "since yesterday afternoon. He denies chest pain, denies abdominal pain, and has no dysuria. "
        "No recent travel, no sick contacts, no recent hospitalization or antibiotics.",
    )
    d.h("Past history")
    d.p(
        "Past medical history: Hypertension. Type 2 diabetes mellitus. History of pneumonia in 2019, treated "
        "as outpatient. No history of heart failure. No known chronic kidney disease.",
    ).annotate(
        PendingAnswer(
            kind=FindingKind.DIAGNOSIS,
            label="pneumonia",
            code="233604007",
            effective_time=iso(at(1, "05:40")),
            expected_status=FindingStatus.NEEDS_REVIEW,
            quote="History of pneumonia in 2019",
            edge_case=EdgeCaseTag.PAST_HISTORY,
        )
    )
    d.p("Family history: Father with heart failure. Mother with type 2 diabetes.").annotate(
        PendingAnswer(
            kind=FindingKind.DIAGNOSIS,
            label="heart failure",
            experiencer=Experiencer.FAMILY,
            expected_status=FindingStatus.NEEDS_REVIEW,
            quote="Father with heart failure",
            edge_case=EdgeCaseTag.FAMILY_HISTORY,
        ),
        PendingAnswer(
            kind=FindingKind.DIAGNOSIS,
            label="type 2 diabetes",
            experiencer=Experiencer.FAMILY,
            expected_status=FindingStatus.NEEDS_REVIEW,
            quote="Mother with type 2 diabetes",
            edge_case=EdgeCaseTag.FAMILY_HISTORY,
        ),
    )
    d.p(
        "Social history: Former smoker, 30 pack-years, quit 2015. Rare alcohol. Lives with spouse.",
        "Home medications: lisinopril 20 mg daily, metformin 1000 mg twice daily, atorvastatin 40 mg nightly.",
    )
    d.h("Exam")
    d.p(
        f"Vitals: BP {v.sbp}/{v.dbp} mmHg  HR {v.hr}  RR {v.rr}  Temp {v.temp_c} C  SpO2 88 % on room air, "
        f"improved to 93 % on 4 L nasal cannula. GCS {v.gcs}.",
    ).annotate(
        PendingAnswer(
            kind=FindingKind.VITAL,
            label="Temp",
            code="8310-5",
            value=v.temp_c,
            unit="C",
            effective_time=iso(at(1, "05:40")),
            quote=f"Temp {v.temp_c} C",
            edge_case=EdgeCaseTag.UNIT_F_VS_C,
        ),
        vital("BP", f"{v.sbp}/{v.dbp}", f"BP {v.sbp}/{v.dbp} mmHg", when=at(1, "05:40")),
        vital("HR", v.hr, f"HR {v.hr}", when=at(1, "05:40")),
        vital("RR", v.rr, f"RR {v.rr}", when=at(1, "05:40")),
        vital("SpO2", 88, "SpO2 88 %", when=at(1, "05:40")),
        vital("SpO2", 93, "improved to 93 %", when=at(1, "05:40")),
        vital("GCS", v.gcs, f"GCS {v.gcs}", when=at(1, "05:40")),
    )
    d.p(
        "General: ill-appearing, confused but follows commands. Neck supple, no meningismus. "
        "Lungs: coarse crackles right base with bronchial breath sounds. Heart: tachycardic, regular, "
        "no murmur. Abdomen soft, non-tender. Skin warm, capillary refill 3 seconds, no rash, no mottling. "
        "Extremities: no edema.",
    )
    d.h("ED course")
    d.p(
        f"Sepsis alert at 05:42. Lactate {data.labs['lactate'].values[0]} mmol/L at 05:55. Blood cultures x2 at 05:58 "
        "before antibiotics. Chest x-ray at 05:50 shows right lower lobe consolidation. Received 2500 mL "
        "lactated Ringer's (30 mL/kg) between 05:50 and 06:40. Vancomycin 1750 mg IV at 06:10 and "
        "piperacillin-tazobactam 4.5 g IV at 06:20. MAP remained 58 after fluids, so norepinephrine was started "
        "peripherally at 06:30 at 0.05 mcg/kg/min.",
    ).annotate(
        lab(data.labs["lactate"], data.labs["lactate"].values[0], when=data.draws[0]),
        vital("MAP", 58, "MAP remained 58"),
    )
    d.h("Results reviewed")
    reviewed = ("wbc", "platelets", "creatinine", "bilirubin", "glucose", "sodium")
    d.p(f"{', '.join(data.lab_str(k, 0) for k in reviewed)}.").annotate(
        *(lab(data.labs[k], data.labs[k].values[0], when=data.draws[0]) for k in reviewed)
    )
    d.h("Assessment")
    d.p(
        "Septic shock secondary to right lower lobe pneumonia. Acute kidney injury, likely prerenal and septic. "
        "Acute hypoxic respiratory failure. Acute metabolic encephalopathy from sepsis. "
        "Meningitis was considered and is unlikely: no meningismus, alternative source identified; lumbar "
        "puncture not indicated at this time. No evidence of disseminated intravascular coagulation. "
        "Presentation is not consistent with heart failure.",
    ).annotate(
        PendingAnswer(
            kind=FindingKind.DIAGNOSIS,
            label="Septic shock",
            code="76571007",
            effective_time=iso(at(1, "05:40")),
            quote="Septic shock",
        ),
        PendingAnswer(
            kind=FindingKind.DIAGNOSIS,
            label="disseminated intravascular coagulation",
            polarity=Polarity.NEGATED,
            effective_time=iso(at(1, "05:40")),
            quote="No evidence of disseminated intravascular coagulation",
            edge_case=EdgeCaseTag.NEGATION,
        ),
    )
    d.h("Plan")
    d.p(
        "Admit to Medical ICU. Central venous access. Continue norepinephrine titrated to MAP 65 or more. "
        "Broad-spectrum antibiotics with azithromycin for atypical coverage. Hold lisinopril and metformin. "
        "Repeat lactate in 4-6 hours. Discussed with ICU attending Dr. B. Example at 06:55.",
    )
    return d


def ed_nursing() -> Doc:
    d = Doc("ED TRIAGE AND NURSING FLOW")
    d.p(f"Triage {us(at(1, '05:02'))}    ESI level 1    RN D. Sample")
    d.p("Chief complaint: confusion, cough, fever. Arrived on 4 L nasal cannula from EMS.")
    d.h("ED nursing timeline")
    d.m("05:02  Triage. Temp 102.4 F oral. BP 84/50 mmHg. HR 124. Placed in resuscitation bay 2.").annotate(
        vital("Temp", 102.4, "Temp 102.4 F", unit="F", when=at(1, "05:02")),
        vital("BP", "84/50", "BP 84/50 mmHg", when=at(1, "05:02")),
        vital("HR", 124, "HR 124", when=at(1, "05:02")),
    )
    d.m(
        "05:10  Second IV 18 g right forearm. Cardiac monitor: sinus tachycardia.",
        "05:42  Sepsis alert called by Dr. A. Placeholder.",
        "05:50  Portable chest x-ray done. LR bolus 1 of 2 started.",
        "05:55  Labs drawn including lactate. 05:58 blood cultures x2 (left and right arm).",
        "06:05  LR bolus 2 of 2 started.",
        "06:10  Vancomycin 1750 mg IV started.  06:20 piperacillin-tazobactam 4.5 g IV started.",
    )
    d.m(
        "06:30  BP 86/44 mmHg, MAP 58. Norepinephrine 0.05 mcg/kg/min started peripherally, right forearm."
    ).annotate(
        vital("BP", "86/44", "BP 86/44 mmHg", when=at(1, "06:30")),
        vital("MAP", 58, "MAP 58", when=at(1, "06:30")),
    )
    d.m(
        "06:40  LR 500 mL bolus. Foley catheter placed, 40 mL dark urine returned.",
        "06:55  Report to ICU. 07:15 transport with RN and RT. 07:20 arrived MICU bed 12.",
    )
    d.h("Belongings and notifications")
    d.p(
        "Spouse at bedside, phone number on file. Glasses and wedding ring sent home with spouse. "
        "Isolation: droplet precautions pending respiratory viral panel (resulted negative 09:40).",
    )
    return d


def icu_hp(data: ChartData) -> Doc:
    v = data.vit(1, "08:00")
    d = Doc("ICU ADMISSION HISTORY AND PHYSICAL")
    d.p(f"Date of Service: {us(at(1, '08:30'))}    Attending: Dr. B. Example    Resident: Dr. J. Mock")
    d.h("Reason for admission")
    d.p("Septic shock requiring vasopressor, pneumonia, acute kidney injury.")
    d.h("History of present illness")
    d.p(
        "69M with hypertension and type 2 diabetes presented 11/09/2026 at 04:58 with 3 days of productive "
        "cough, fever and 1 night of confusion. In the ED he was hypotensive to 84/50 mmHg despite 2.5 L "
        "crystalloid, febrile to 102.4 F, and hypoxic to 88 % on room air. Chest x-ray showed right lower lobe "
        f"consolidation. Initial {data.lab_str('lactate', 0)}. He received vancomycin and piperacillin-tazobactam within "
        "one hour of arrival, and norepinephrine was started at 06:30.",
    ).annotate(
        vital("BP", "84/50", "hypotensive to 84/50 mmHg"),
        vital("Temp", 102.4, "febrile to 102.4 F", unit="F"),
        vital("SpO2", 88, "hypoxic to 88 %"),
        lab(data.labs["lactate"], data.labs["lactate"].values[0], when=data.draws[0]),
    )
    d.p(
        "Since ICU arrival at 07:20 norepinephrine was increased to 0.10 mcg/kg/min at 07:30 for MAP 61. "
        "A right internal jugular central line was placed at 07:45 (see procedure note) and an arterial line "
        "at 08:20.",
    ).annotate(vital("MAP", 61, "MAP 61", when=at(1, "07:30")))
    d.h("Past medical, surgical, family and social history")
    d.p(
        "PMH: Hypertension (2009). Type 2 diabetes (2014), last HbA1c 7.4 % in 08/2026. Pneumonia in 2019. "
        "Denies asthma or COPD. Never diagnosed with sleep apnea.",
        "PSH: Appendectomy 1988. Right knee arthroscopy 2017.",
        "FH: Father died at 78 with heart failure. Mother with type 2 diabetes. Brother with colon cancer at 64.",
        "SH: Retired electrician. Former smoker, quit 2015. Alcohol 1-2 drinks per week. No drug use.",
    )
    d.h("Review of systems")
    d.p(
        "Positive for cough, sputum, fever, chills, confusion, decreased urine. Negative for chest pain, "
        "hemoptysis, abdominal pain, diarrhea, dysuria, rash, headache and neck stiffness.",
    )
    d.h("Physical exam")
    d.p(f"Vitals: {vitals_sentence(v)} Weight {WEIGHT_KG} kg.").annotate(
        *vitals_sentence_items(v, at(1, "08:30"))
    )
    d.p(
        "Neuro: GCS 13 (E3 V4 M6), moves all extremities, no focal deficit. "
        "HEENT: dry mucous membranes. Neck: right IJ line in place, no meningismus. "
        "Chest: decreased breath sounds and crackles right base, egophony present. "
        "CV: tachycardic, regular, no murmurs, no JVD. "
        "Abdomen: soft, non-tender, normal bowel sounds. GU: Foley with scant concentrated urine. "
        "Skin: warm, no mottling, no petechiae. Extremities: no edema, no calf tenderness.",
    ).annotate(vital("GCS", 13, "GCS 13", when=at(1, "08:30")))
    d.h("Data")
    d.p(
        f"Labs 05:55: {data.lab_str('wbc', 0)}, {data.lab_str('hemoglobin', 0)}, {data.lab_str('platelets', 0)}, "
        f"{data.lab_str('sodium', 0)}, {data.lab_str('potassium', 0)}, {data.lab_str('creatinine', 0)} "
        f"(baseline 0.9 mg/dL in 08/2026), {data.lab_str('bilirubin', 0)}, {data.lab_str('glucose', 0)}, "
        f"{data.lab_str('lactate', 0)}.",
    ).annotate(
        PendingAnswer(
            kind=FindingKind.LAB,
            label="Creatinine",
            code="2160-0",
            value=0.9,
            unit="mg/dL",
            expected_status=FindingStatus.NEEDS_REVIEW,
            quote="baseline 0.9 mg/dL in 08/2026",
            edge_case=EdgeCaseTag.BASELINE_VALUE,
        ),
        *(
            lab(data.labs[k], data.labs[k].values[0], when=data.draws[0])
            for k in (
                "wbc",
                "hemoglobin",
                "platelets",
                "sodium",
                "potassium",
                "creatinine",
                "bilirubin",
                "glucose",
                "lactate",
            )
        ),
    )
    d.p(
        "ABG 07:50 on 4 L: pH 7.29, pCO2 31 mmHg, pO2 68 mmHg, HCO3 15 mmol/L. "
        "INR 1.3. Fibrinogen 410 mg/dL. Troponin I 0.03 ng/mL. Procalcitonin 18.6 ng/mL. "
        "ECG: sinus tachycardia 122, no ST changes.",
    ).annotate(vital("HR", 122, "sinus tachycardia 122"))
    d.h("Assessment and plan")
    d.p(
        "1. Septic shock due to community-acquired right lower lobe pneumonia. SOFA score 9. Continue "
        "norepinephrine, goal MAP 65 or more. Vancomycin (pharmacy to dose) plus piperacillin-tazobactam plus "
        "azithromycin. Follow blood cultures, sputum culture, urine Legionella and pneumococcal antigens, "
        "MRSA nares PCR. Repeat lactate at 11:00. No stress-dose steroids for now; reconsider if "
        "norepinephrine exceeds 0.25 mcg/kg/min.",
    ).annotate(
        PendingAnswer(
            kind=FindingKind.VITAL,
            label="MAP",
            code="8478-0",
            value=65,
            unit="mmHg",
            expected_status=FindingStatus.NEEDS_REVIEW,
            quote="goal MAP 65 or more",
            edge_case=EdgeCaseTag.TARGET_OR_THRESHOLD,
        )
    )
    d.p(
        "2. Acute hypoxic respiratory failure. Nasal cannula 4 L, goal SpO2 92-96 %. Not intubated. "
        "Low threshold for high-flow nasal cannula.",
    ).annotate(
        PendingAnswer(
            kind=FindingKind.VITAL,
            label="SpO2",
            code="59408-5",
            value="92-96",
            unit="%",
            expected_status=FindingStatus.NEEDS_REVIEW,
            quote="goal SpO2 92-96 %",
            edge_case=EdgeCaseTag.TARGET_OR_THRESHOLD,
        )
    )
    d.p(
        "3. Acute kidney injury (KDIGO stage 2 by creatinine 1.9 from 0.9). Likely septic and prerenal. "
        "Strict intake and output, avoid nephrotoxins, renally dose medications. Hold lisinopril and metformin.",
    ).annotate(
        lab(data.labs["creatinine"], "1.9", quote="creatinine 1.9", unit=None),
        lab(
            data.labs["creatinine"],
            "0.9",
            quote="from 0.9",
            unit=None,
            status=FindingStatus.NEEDS_REVIEW,
            edge=EdgeCaseTag.BASELINE_VALUE,
        ),
    )
    d.p("4. Thrombocytopenia, likely sepsis related. No evidence of DIC: INR 1.3, fibrinogen normal. Trend.")
    d.p(
        "5. Type 2 diabetes with stress hyperglycemia. Insulin lispro sliding scale, goal glucose 140-180."
    ).annotate(
        lab(
            data.labs["glucose"],
            "140-180",
            quote="goal glucose 140-180",
            unit=None,
            edge=EdgeCaseTag.TARGET_OR_THRESHOLD,
        )
    )
    d.p(
        "6. Acute metabolic encephalopathy, expected to improve with treatment of sepsis.",
        "Prophylaxis: heparin 5000 units SQ q12h starting 21:00, pantoprazole while on vasopressor. "
        "Code status: full code, confirmed with patient and spouse. Critical care time 75 minutes.",
    )
    return d


def procedure_note() -> Doc:
    d = Doc("PROCEDURE NOTES")
    d.h(f"Central venous catheter - {us(at(1, '07:45'))}")
    d.annotate(
        PendingAnswer(
            kind=FindingKind.PROCEDURE,
            label="Central venous catheter",
            value="performed",
            effective_time=iso(at(1, "07:45")),
            quote="Central venous catheter",
        )
    )
    d.p(
        "Operator: Dr. J. Mock, supervised by Dr. B. Example. Indication: vasopressor administration. "
        "Consent: emergency, spouse informed. Time-out performed at 07:43.",
        "Right internal jugular vein, ultrasound-guided, full sterile barrier. 7 Fr triple-lumen catheter, "
        "secured at 15 cm. All ports aspirate and flush. Estimated blood loss under 5 mL. "
        "No complications. Procedure ended 08:00.",
        "Post-procedure chest x-ray at 08:10: tip in the lower superior vena cava, no pneumothorax.",
    )
    d.h(f"Arterial line - {us(at(1, '08:20'))}")
    d.annotate(
        PendingAnswer(
            kind=FindingKind.PROCEDURE,
            label="Arterial line",
            value="performed",
            effective_time=iso(at(1, "08:20")),
            quote="Arterial line",
        )
    )
    d.p(
        "Left radial artery, 20 g catheter, ultrasound-guided after a normal modified Allen test. Good waveform. "
        "No complications. Peripheral norepinephrine moved to central line at 08:25; peripheral site without "
        "infiltration.",
    )
    d.h(f"Foley catheter - {us(at(1, '06:40'))} (ED)")
    d.annotate(
        PendingAnswer(
            kind=FindingKind.PROCEDURE,
            label="Foley catheter",
            value="performed",
            effective_time=iso(at(1, "06:40")),
            quote="Foley catheter",
        )
    )
    d.p("16 Fr, placed by RN D. Sample for strict output monitoring. 40 mL dark urine on placement.")
    return d


def vitals_page(day: int, data: ChartData) -> Doc:
    date = ARRIVAL.date() + timedelta(days=day - 1)
    d = Doc(f"ICU FLOWSHEET - VITAL SIGNS - {date:%m/%d/%Y}")
    freq = {1: "hourly", 2: "every 2 hours", 3: "every 4 hours until transfer"}[day]
    d.p(f"Frequency: {freq}. BP from arterial line after 08:20 on 11/09. UOP = urine output (Foley), mL/h.")
    d.m(
        "Time   HR   BP (mmHg)  MAP  RR  Temp C  SpO2 %  O2 device  GCS  UOP mL/h",
        "-----  ---  ---------  ---  --  ------  ------  ---------  ---  --------",
    )
    for v in (v for v in data.vitals if v.when.date() == date):
        d.m(flowsheet_row(v)).annotate(*flowsheet_row_items(v))
    d.gap().h("Vasopressor and drips this day")
    drips = [
        f"{hm(e.when)}  {e.med}  {e.dose}  ({e.status})"
        for e in data.mar
        if e.when.date() == date and e.med == NE
    ]
    d.m(*(drips or ["No vasopressor this day."]))
    d.gap().h("Assessments")
    notes: dict[int, list[str]] = {
        1: [
            "Pain (CPOT) 1-2 throughout. RASS 0 to -1. Skin intact, Braden 14, turned every 2 hours.",
            "Fall risk high: bed alarm on. Restraints: none. Delirium screen (CAM-ICU): positive at 08:00, "
            "negative at 20:00.",
        ],
        2: [
            "Pain (CPOT) 0-1. RASS 0. CAM-ICU negative at 08:00 and 20:00. Out of bed to chair 14:00 for 1 hour.",
            "Fever 38.4 C at 11:00, acetaminophen given at 11:20, recheck 12:00 37.6 C.",
        ],
        3: [
            "Pain 0/10. Ambulated in hallway with physical therapy at 10:15, SpO2 95 % on room air while walking.",
            "Tolerating regular diabetic diet. Central line removed at 12:40, tip intact. Arterial line removed 08:15.",
        ],
    }
    keyed = {
        "Fever 38.4 C at 11:00, acetaminophen given at 11:20, recheck 12:00 37.6 C.": [
            vital("Temp", 38.4, "Fever 38.4 C", unit="C", when=at(2, "11:00")),
            vital("Temp", 37.6, "recheck 12:00 37.6 C", unit="C", when=at(2, "12:00")),
        ],
    }
    for line in notes[day]:
        d.p(line)
        if line in keyed:
            d.annotate(*keyed[line])
        if "SpO2 95 % on room air" in line:
            d.annotate(vital("SpO2", 95, "SpO2 95 %", when=at(3, "10:15")))
    return d


def lab_report(day: int, data: ChartData) -> Doc:
    date = ARRIVAL.date() + timedelta(days=day - 1)
    d = Doc(f"LABORATORY RESULTS - {date:%Y-%m-%d}")
    d.p("Performing lab: Synthetic Regional Medical Center Core Laboratory. Flags: H high, L low.")
    for i, drawn in enumerate(data.draws):
        if drawn.date() != date:
            continue
        resulted = drawn + timedelta(minutes=17 + 3 * i)
        d.gap().h(
            f"Collected: {drawn:%Y-%m-%d %H:%M}    Received: {hm(drawn + timedelta(minutes=6))}    "
            f"Resulted: {hm(resulted)}"
        )
        for key, ld in data.labs.items():
            val = ld.values[i]
            if key == "potassium" and i == HEMOLYZED_DRAW:
                d.m(lab_line(ld, val, "HEMOLYZED - redraw requested")).annotate(
                    PendingAnswer(
                        kind=FindingKind.LAB,
                        label=ld.name,
                        code=ld.loinc,
                        value=float(val),
                        unit=ld.unit,
                        effective_time=iso(drawn),
                        expected_status=FindingStatus.NEEDS_REVIEW,
                        quote=f"{ld.name} {val} {ld.unit}",
                        edge_case=EdgeCaseTag.HEMOLYZED_SPECIMEN,
                    )
                )
            else:
                d.m(lab_line(ld, val)).annotate(
                    PendingAnswer(
                        kind=FindingKind.LAB,
                        label=ld.name,
                        code=ld.loinc,
                        value=float(val),
                        unit=ld.unit,
                        effective_time=iso(drawn),
                        quote=f"{ld.name} {val} {ld.unit}",
                    )
                )
        if i == HEMOLYZED_DRAW:
            d.gap().h(
                f"Collected: {K_REDRAW:%Y-%m-%d %H:%M}    Resulted: {hm(K_REDRAW + timedelta(minutes=22))}"
                "    (redraw)"
            )
            k_def = data.labs["potassium"]
            d.m(lab_line(k_def, K_REDRAW_VALUE, "redraw, not hemolyzed")).annotate(
                PendingAnswer(
                    kind=FindingKind.LAB,
                    label=k_def.name,
                    code=k_def.loinc,
                    value=float(K_REDRAW_VALUE),
                    unit=k_def.unit,
                    effective_time=iso(K_REDRAW),
                    quote=f"{k_def.name} {K_REDRAW_VALUE} {k_def.unit}",
                    edge_case=EdgeCaseTag.HEMOLYZED_REDRAW,
                )
            )
        if i == 0:
            d.m("Lactate called to Dr. A. Placeholder at 06:12 by lab tech K. Testtech (critical value).")
    if day == 1:
        d.gap().h("Other results 11/09/2026")
        d.m(
            "07:50  ABG: pH 7.29  pCO2 31 mmHg  pO2 68 mmHg  HCO3 15 mmol/L  (4 L NC)",
            "07:50  INR 1.3   PTT 34 s   Fibrinogen 410 mg/dL   D-dimer 2.8 ug/mL FEU",
            "07:50  Troponin I 0.03 ng/mL   Procalcitonin 18.6 ng/mL   BNP 140 pg/mL",
            "09:40  Respiratory viral panel (influenza, RSV, SARS-CoV-2): NOT DETECTED",
        )
    if day == 2:
        d.gap().h("Other results 11/10/2026")
        d.m(
            "05:00  Vancomycin trough 24.1 mcg/mL  H  (target 15-20)",
            "05:00  Magnesium 1.7 mg/dL   Phosphorus 2.4 mg/dL",
            "05:00  Procalcitonin 11.2 ng/mL",
        )
    return d


def cumulative_labs(data: ChartData) -> Doc:
    end_date = ARRIVAL.date() + timedelta(days=data.days - 1)
    d = Doc(f"CUMULATIVE LABORATORY SUMMARY {ARRIVAL:%m/%d}-{end_date:%m/%d}")
    d.p("Values as reported. * = hemolyzed specimen (see redraw 11/09 23:40 potassium 4.4 mmol/L).").annotate(
        lab(data.labs["potassium"], K_REDRAW_VALUE, quote="potassium 4.4 mmol/L", when=K_REDRAW)
    )
    display_draws = data.draws[:7]
    header = "Test              " + "".join(f"{t:%m/%d %H:%M}  " for t in display_draws)
    d.m(header, "-" * len(header))
    for key, ld in data.labs.items():
        cells = [
            v + ("*" if key == "potassium" and i == HEMOLYZED_DRAW else "")
            for i, v in enumerate(ld.values[: len(display_draws)])
        ]
        row = f"{ld.name:<18}" + "".join(f"{c:>11}  " for c in cells)
        d.m(row).annotate(
            *(
                lab(
                    ld,
                    c.rstrip("*"),
                    quote=row.rstrip(),
                    when=display_draws[i],
                    status=FindingStatus.NEEDS_REVIEW if c.endswith("*") else FindingStatus.ACCEPTED,
                    edge=EdgeCaseTag.HEMOLYZED_SPECIMEN if c.endswith("*") else None,
                )
                for i, c in enumerate(cells)
            )
        )
    d.gap().h("Trend comments (auto-generated by lab system)")
    if len(data.draws) >= 3:
        d.p(
            f"Lactate peaked at {data.labs['lactate'].values[1]} mmol/L on 11/09 11:00 and normalized by 11/10 05:00. "
            f"Creatinine peaked at {data.labs['creatinine'].values[2]} mg/dL on 11/09 17:00. "
            f"Platelet nadir {data.labs['platelets'].values[2]} K/uL on 11/09 17:00.",
        ).annotate(
            lab(
                data.labs["lactate"],
                data.labs["lactate"].values[1],
                quote=f"Lactate peaked at {data.labs['lactate'].values[1]} mmol/L",
                when=data.draws[1],
            ),
            lab(
                data.labs["creatinine"],
                data.labs["creatinine"].values[2],
                quote=f"Creatinine peaked at {data.labs['creatinine'].values[2]} mg/dL",
                when=data.draws[2],
            ),
            lab(
                data.labs["platelets"],
                data.labs["platelets"].values[2],
                quote=f"Platelet nadir {data.labs['platelets'].values[2]} K/uL",
                when=data.draws[2],
            ),
        )
    return d


def microbiology() -> Doc:
    d = Doc("MICROBIOLOGY")
    d.h("Blood culture set 1 - collected 11/09/2026 05:58, left antecubital")
    d.m(
        "11/09 06:30  Received in lab.",
        "11/10 03:12  PRELIMINARY: Growth detected in aerobic bottle at 21 h.",
        "             Gram stain: gram-positive cocci in pairs and chains. Called to RN F. Placeholder 03:20.",
        "11/10 16:45  Organism identified: Streptococcus pneumoniae (MALDI-TOF).",
        "11/11 09:30  FINAL. Susceptibilities:",
        "               Penicillin (non-meningitis)  MIC 0.06   S",
        "               Ceftriaxone (non-meningitis) MIC 0.12   S",
        "               Levofloxacin                 MIC 1      S",
        "               Vancomycin                   MIC 0.5    S",
        "               Erythromycin                 MIC >2     R",
    )
    d.h("Blood culture set 2 - collected 11/09/2026 05:58, right antecubital")
    d.m(
        "11/10 05:00  No growth at 24 hours.",
        "11/11 05:00  No growth at 48 hours. Final report pending at 5 days.",
    )
    d.h("Other microbiology")
    d.m(
        "11/09 07:05  Sputum culture (expectorated): Gram stain >25 PMN, rare epithelial cells,",
        "             many gram-positive diplococci.",
        "11/10 14:10  Sputum culture: Streptococcus pneumoniae, moderate growth. Normal flora.",
        "11/09 14:20  Streptococcus pneumoniae urinary antigen: POSITIVE",
        "11/09 14:20  Legionella pneumophila urinary antigen: NEGATIVE",
        "11/09 16:00  MRSA nares PCR: NEGATIVE",
        "11/09 09:40  Respiratory viral panel: NOT DETECTED",
        "11/09 06:50  Urinalysis: no leukocyte esterase, nitrite negative, 0-2 WBC/hpf.",
        "11/11 07:30  Urine culture (collected 11/09 06:50): no growth.",
    )
    return d


def imaging() -> Doc:
    d = Doc("IMAGING REPORTS")
    reports = [
        (
            "XR CHEST 1 VIEW PORTABLE",
            at(1, "05:50"),
            "Dr. L. Rad",
            "Indication: fever, hypoxia. Findings: dense consolidation in the right lower lobe with air "
            "bronchograms. No pleural effusion. No pneumothorax. Heart size normal. "
            "Impression: right lower lobe pneumonia.",
        ),
        (
            "XR CHEST 1 VIEW PORTABLE",
            at(1, "08:10"),
            "Dr. L. Rad",
            "Indication: central line placement. Findings: new right internal jugular catheter with tip in the "
            "lower superior vena cava. No pneumothorax. Unchanged right lower lobe consolidation. "
            "Impression: appropriate line position, no pneumothorax.",
        ),
        (
            "XR CHEST 1 VIEW PORTABLE",
            at(2, "06:00"),
            "Dr. M. Imager",
            "Comparison 11/09/2026 08:10. Findings: right lower lobe consolidation is stable. New small right "
            "pleural effusion. No pulmonary edema. Lines unchanged. Impression: stable pneumonia, small "
            "parapneumonic effusion; ultrasound can assess if clinically indicated.",
        ),
        (
            "US RENAL COMPLETE",
            at(2, "13:15"),
            "Dr. M. Imager",
            "Indication: acute kidney injury. Findings: right kidney 11.2 cm, left kidney 11.5 cm. Normal "
            "cortical echogenicity. No hydronephrosis. No stones. Bladder decompressed by Foley. "
            "Impression: normal renal ultrasound, no obstruction.",
        ),
        (
            "US CHEST LIMITED (point-of-care, ICU)",
            at(2, "15:30"),
            "Dr. B. Example",
            "Small simple-appearing right effusion, maximal depth 1.4 cm. Not amenable to safe tap and not "
            "large enough to require drainage. No loculations. Plan: monitor.",
        ),
    ]
    for title, when, reader, text in reports:
        d.h(f"{title} - {us(when)}")
        d.p(f"Read by: {reader}", text)
        d.gap()
    return d


def mar_page(day: int, data: ChartData) -> Doc:
    date = ARRIVAL.date() + timedelta(days=day - 1)
    d = Doc(f"MEDICATION ADMINISTRATION RECORD - {date:%m/%d/%Y}")
    d.p("All administrations scanned with barcode unless noted. Times are administration start times.")
    d.m(
        f"{'Time':<6} {'Medication':<25} {'Dose':<16} {'Route':<5} {'Status':<12} {'By':<18} Comment",
        "-" * 100,
    )
    for e in (e for e in data.mar if e.when.date() == date):
        d.m(mar_row(e)).annotate(mar_item(e), *_mar_note_values(e, data))
    d.gap().h("Active orders at end of day")
    orders = {
        1: [
            "Norepinephrine 0-0.3 mcg/kg/min IV, titrate to MAP 65 or more.",
            "Piperacillin-tazobactam 4.5 g IV every 8 hours (extended infusion).",
            "Vancomycin per pharmacy, next dose per trough. Azithromycin 500 mg IV daily x 3 days.",
            "Heparin 5000 units SQ every 12 hours. Insulin lispro sliding scale before meals and at bedtime.",
            "HOLD: lisinopril, metformin (acute kidney injury).",
        ],
        2: [
            "Ceftriaxone 2 g IV every 24 hours starting 11/11 06:00 (narrowed per culture).",
            "Azithromycin 500 mg IV daily, last dose 11/11. Pantoprazole 40 mg IV daily.",
            "Vancomycin DISCONTINUED 11/10 10:30. Piperacillin-tazobactam DISCONTINUED 11/10 22:30.",
            "Norepinephrine DISCONTINUED 11/10 15:00.",
        ],
        3: [
            "Ceftriaxone 2 g IV every 24 hours, planned total 10-14 days for bacteremia (ID to advise).",
            "Pantoprazole to stop on transfer (no longer on vasopressor). Atorvastatin 40 mg PO nightly resumed.",
            "Lisinopril and metformin remain on hold until creatinine is at baseline.",
        ],
    }
    d.p(*orders[day])
    return d


def _mar_note_values(e: MarEntry, data: ChartData) -> list[PendingAnswer]:
    """Measurements written in a MAR comment (the reason a dose was given or changed)."""
    if e.note == "MAP 58":
        return [vital("MAP", 58, "MAP 58", when=e.when)]
    if e.note.startswith("Temp "):
        t = float(e.note.split()[1])
        return [vital("Temp", t, e.note, unit="C", when=e.when)]
    if e.note.startswith("glucose "):
        return [lab(data.labs["glucose"], e.note.split()[1], quote=e.note, unit=None, when=e.when)]
    if e.note.startswith("MAP > 65"):
        return [
            vital(
                "MAP", 65, "MAP > 65", status=FindingStatus.NEEDS_REVIEW, edge=EdgeCaseTag.TARGET_OR_THRESHOLD
            )
        ]
    return []


def io_summary(data: ChartData) -> Doc:
    d = Doc("INTAKE AND OUTPUT SUMMARY")
    d.p(
        "8-hour shift totals in mL. ED fluids (2500 mL LR plus about 300 mL EMS saline) counted in first shift."
    )
    d.m(
        "Shift start        IV/infusions   PO    Total in   Urine   Net",
        "----------------   ------------   ---   --------   -----   ------",
    )
    cum = 0
    for start, iv, po, urine in data.io:
        net = iv + po - urine
        cum += net
        d.m(f"{start:%m/%d/%Y %H:%M}   {iv:>12}   {po:>3}   {iv + po:>8}   {urine:>5}   {net:>+6}")
    d.gap().p(
        f"Cumulative net balance since arrival: {cum:+d} mL. Admission weight {WEIGHT_KG} kg; "
        "11/11 05:00 weight 84.1 kg."
    )
    return d


def nursing_notes(data: ChartData) -> Doc:
    d = Doc("ICU NURSING NOTES")
    notes = [
        (
            at(1, "18:30"),
            "RN E. Example",
            "Day shift 07:00-19:00",
            "Received from ED at 07:20 on norepinephrine 0.05 mcg/kg/min. Titrated to 0.12 by 09:00 for MAP "
            "in the low 60s, weaned to 0.10 at 13:00. Central line and arterial line placed this morning without "
            "issue. Urine output 15-20 mL/h this morning, improving to 40 mL/h by afternoon. Patient confused "
            "this morning, CAM-ICU positive; by 16:00 oriented to person and place. Spouse updated at bedside.",
        ),
        (
            at(2, "06:30"),
            "RN F. Placeholder",
            "Night shift 19:00-07:00",
            "Norepinephrine weaned to 0.06 mcg/kg/min by 02:00. Potassium 6.4 at 23:00 reported as hemolyzed; "
            "redraw at 23:40 was 4.4, Dr. J. Mock aware, no treatment given. Blood culture called at 03:20: "
            "gram-positive cocci in 1 of 2 sets, MD notified 03:22. Vancomycin 06:00 dose held per pharmacy for "
            "trough 24.1. Slept in short periods. No chest pain.",
        ),
        (
            at(2, "02:15"),
            "RN F. Placeholder",
            "LATE ENTRY for 11/09/2026 23:20",
            "At 23:20 on 11/09 patient pulled at the right forearm peripheral IV while sleeping; site intact, "
            "catheter not dislodged, no bleeding. Reoriented. Mitts not needed. Dr. J. Mock aware at 23:30.",
        ),
        (
            at(2, "18:40"),
            "RN G. Testnurse",
            "Day shift 07:00-19:00",
            "Norepinephrine off at 15:00, MAP 68-74 since. Fever 38.4 C at 11:00, acetaminophen at 11:20 with "
            "effect. Nephrology saw patient at 11:30. Renal ultrasound at 13:15. Out of bed to chair 14:00. "
            "Weaned to 2 L nasal cannula. Taking sips and clear liquids, advanced to full liquids at dinner. "
            "Urine output 90-100 mL/h.",
        ),
        (
            at(3, "06:20"),
            "RN F. Placeholder",
            "Night shift 19:00-07:00",
            "Hemodynamically stable off vasopressor. Last piperacillin-tazobactam at 22:20, then discontinued; "
            "first ceftriaxone at 06:00. Room air since 00:00 with SpO2 94-96 %. Slept well. Alert and oriented x4.",
        ),
        (
            at(3, "14:10"),
            "RN G. Testnurse",
            "Day shift 07:00-14:15 (transfer)",
            "Arterial line removed 08:15, central line removed 12:40, tip intact, pressure held 5 minutes. "
            "Foley removed 09:00, voided 350 mL at 13:00. Walked 60 m with PT. Report given to 5W RN at 14:05, "
            "transferred to 5W-08 at 14:15 by wheelchair with belongings and spouse.",
        ),
    ]
    k = data.labs["potassium"]
    keyed = {
        "Potassium 6.4 at 23:00": [
            lab(
                k,
                "6.4",
                quote="Potassium 6.4",
                unit=None,
                when=at(1, "23:00"),
                status=FindingStatus.NEEDS_REVIEW,
                edge=EdgeCaseTag.HEMOLYZED_SPECIMEN,
            ),
            lab(k, K_REDRAW_VALUE, quote="redraw at 23:40 was 4.4", unit=None, when=K_REDRAW),
        ],
        "MAP 68-74": [
            vital("MAP", "68-74", "MAP 68-74", status=FindingStatus.NEEDS_REVIEW),
            vital("Temp", 38.4, "Fever 38.4 C", unit="C", when=at(2, "11:00")),
        ],
        "SpO2 94-96 %": [vital("SpO2", "94-96", "SpO2 94-96 %", status=FindingStatus.NEEDS_REVIEW)],
    }
    cutoff = ARRIVAL.date() + timedelta(days=data.days - 1)
    for when, author, shift, text in notes:
        if when.date() > cutoff:
            continue
        d.h(f"{us(when)}  {author}  -  {shift}")
        if "LATE ENTRY" in shift:
            d.annotate(
                PendingAnswer(
                    kind=FindingKind.PROCEDURE,
                    label="Late entry nursing note",
                    effective_time=iso(at(1, "23:20")),
                    expected_status=FindingStatus.NEEDS_REVIEW,
                    quote="LATE ENTRY for 11/09/2026 23:20",
                    edge_case=EdgeCaseTag.LATE_ENTRY,
                )
            )
        d.p(text)
        for phrase, items in keyed.items():
            if phrase in text:
                d.annotate(*items)
        d.gap()
    return d


def progress_note(day: int, data: ChartData) -> Doc:
    date = ARRIVAL.date() + timedelta(days=day - 1)
    v = data.vit(day, "08:00")
    draw = 4 if day == 2 else 6
    d = Doc(f"ICU PROGRESS NOTE - HOSPITAL DAY {day}")
    d.p(f"Date of Service: {date:%m/%d/%Y} {'09:40' if day == 2 else '08:50'}    Attending: Dr. B. Example")
    d.h("Interval events")
    if day == 2:
        d.p(
            "Norepinephrine weaned from a peak of 0.12 to 0.06 mcg/kg/min overnight. Hemolyzed potassium overnight, "
            "redraw normal. Blood culture 1 of 2 with gram-positive cocci in pairs and chains at 03:12. "
            "Vancomycin trough 24.1, dose held. MRSA nares PCR negative. Pneumococcal urinary antigen positive.",
        )
    else:
        d.p(
            "Off norepinephrine since 11/10 15:00. Blood culture grew Streptococcus pneumoniae, penicillin and "
            "ceftriaxone susceptible; narrowed to ceftriaxone, first dose 06:00 today. On room air since midnight. "
            "Afebrile since 11/10 12:00.",
        )
    d.h("Subjective")
    d.p(
        "Feels less short of breath, cough still productive. Denies chest pain."
        if day == 2
        else "Feels much better, hungry, wants to walk. Denies chest pain, denies diarrhea."
    )
    d.h("Objective")
    seen_at = at(day, "09:40" if day == 2 else "08:50")
    d.p(f"Vitals: {vitals_sentence(v)}").annotate(*vitals_sentence_items(v, seen_at))
    labs_today = ("lactate", "creatinine", "wbc", "platelets", "potassium", "bilirubin", "glucose")
    d.p(f"Labs today: {', '.join(data.lab_str(k, draw) for k in labs_today)}.").annotate(
        *(lab(data.labs[k], data.labs[k].values[draw], when=data.draws[draw]) for k in labs_today)
    )
    d.p(
        "Exam: alert and oriented x3, crackles right base improved, no edema, central line site clean."
        if day == 2
        else "Exam: alert and oriented x4, few crackles right base, lines removed or planned for removal today.",
    )
    d.h("Assessment and plan")
    if day == 2:
        cr = data.labs["creatinine"]
        d.p(
            "1. Septic shock due to pneumococcal pneumonia with bacteremia, improving. Wean norepinephrine to "
            "off, goal MAP 65 or more. Stop vancomycin (MRSA PCR negative, AKI, trough high). Continue "
            "piperacillin-tazobactam and azithromycin until identification; narrow when susceptibilities return.",
        ).annotate(
            vital(
                "MAP",
                65,
                "goal MAP 65 or more",
                status=FindingStatus.NEEDS_REVIEW,
                edge=EdgeCaseTag.TARGET_OR_THRESHOLD,
            )
        )
        d.p(
            "2. Acute kidney injury, creatinine peaked at 2.6 on 11/09 17:00, now "
            f"{cr.values[draw]}. Nephrology consult today. Renal ultrasound.",
        ).annotate(
            lab(cr, "2.6", quote="creatinine peaked at 2.6", unit=None, when=data.draws[2]),
            lab(cr, cr.values[draw], quote=f"now {cr.values[draw]}", unit=None, when=data.draws[draw]),
        )
        d.p(
            "3. Acute hypoxic respiratory failure improving; wean oxygen to keep SpO2 92 % or more. Small right "
            "effusion on chest x-ray; point-of-care ultrasound later today.",
        ).annotate(
            vital(
                "SpO2",
                92,
                "SpO2 92 % or more",
                status=FindingStatus.NEEDS_REVIEW,
                edge=EdgeCaseTag.TARGET_OR_THRESHOLD,
            )
        )
        d.p("4. Thrombocytopenia improving. Still no evidence of DIC.")
        d.p("5. Diabetes: glucose 128-151 on sliding scale. Continue.").annotate(
            lab(data.labs["glucose"], "128-151", quote="glucose 128-151", unit=None)
        )
        d.p("Disposition: remain in ICU today. Critical care time 40 minutes.")
    else:
        d.p(
            "1. Pneumococcal bacteremia and pneumonia, shock resolved. Ceftriaxone 2 g IV daily; infectious "
            "disease input on duration (likely 10-14 days given bacteremia). Repeat blood cultures not required "
            "for S. pneumoniae with clinical improvement. Complete azithromycin today.",
        )
        d.p(
            f"2. Acute kidney injury resolving, {data.lab_str('creatinine', draw)}. Continue holding lisinopril and "
            "metformin. Recheck in the morning.",
        ).annotate(lab(data.labs["creatinine"], data.labs["creatinine"].values[draw], when=data.draws[draw]))
        d.p(
            "3. Respiratory failure resolved, on room air.",
            "4. Remove central line, arterial line and Foley. Ambulate with physical therapy.",
            "Disposition: transfer to medical floor this afternoon.",
        )
    return d


def nephrology_consult(data: ChartData) -> Doc:
    cr = data.labs["creatinine"]
    d = Doc("NEPHROLOGY CONSULTATION")
    d.p(
        f"Date of Service: {us(at(2, '11:30'))}    Consultant: Dr. H. Synthetic    Requested by: Dr. B. Example"
    )
    d.h("Reason for consult")
    d.p("Acute kidney injury in the setting of septic shock.")
    d.h("History")
    d.p(
        "Baseline creatinine 0.9 mg/dL (08/2026). On arrival 11/09 05:55 creatinine was 1.9 mg/dL, peaking at "
        "2.6 mg/dL at 17:00 the same day, and 2.1 mg/dL this morning. Oliguric for the first 10 hours (15-20 "
        "mL/h), now 90-100 mL/h. Received vancomycin (trough 24.1) and piperacillin-tazobactam. Home lisinopril "
        "and metformin held since admission. No IV contrast this admission. No history of kidney disease.",
    ).annotate(
        lab(
            cr,
            "0.9",
            quote="Baseline creatinine 0.9 mg/dL",
            status=FindingStatus.NEEDS_REVIEW,
            edge=EdgeCaseTag.BASELINE_VALUE,
        ),
        lab(cr, "1.9", quote="creatinine was 1.9 mg/dL", when=data.draws[0]),
        lab(cr, "2.6", quote="peaking at 2.6 mg/dL", when=data.draws[2]),
        lab(cr, cr.values[4], quote=f"{cr.values[4]} mg/dL this morning", when=data.draws[4]),
    )
    d.h("Data")
    d.p(
        f"{data.lab_str('sodium', 4)}, {data.lab_str('potassium', 4)}, {data.lab_str('creatinine', 4)}. "
        "Bicarbonate 19 mmol/L. Urinalysis 11/09: specific gravity 1.028, no protein, no blood, bland sediment "
        "with a few hyaline casts. FENa 0.6 % on 11/09 at 07:00. Renal ultrasound pending at the time of this "
        "note (later normal).",
    ).annotate(
        *(
            lab(data.labs[k], data.labs[k].values[4], when=data.draws[4])
            for k in ("sodium", "potassium", "creatinine")
        )
    )
    d.h("Assessment")
    d.p(
        "Acute kidney injury KDIGO stage 2, mixed prerenal and septic, with possible contribution from the "
        "vancomycin and piperacillin-tazobactam combination. Now non-oliguric and improving. No indication for "
        "renal replacement therapy: no refractory hyperkalemia (the 6.4 value was hemolyzed and the redraw was "
        "4.4), no volume overload, no uremic symptoms. Acute tubular necrosis is less likely given FENa below 1 % "
        "and bland sediment, but is not excluded.",
    ).annotate(
        PendingAnswer(
            kind=FindingKind.DIAGNOSIS,
            label="Acute tubular necrosis",
            certainty=Certainty.SUSPECTED,
            effective_time=iso(at(2, "11:30")),
            expected_status=FindingStatus.NEEDS_REVIEW,
            quote="Acute tubular necrosis is less likely",
            edge_case=EdgeCaseTag.UNCERTAIN,
        ),
        lab(
            data.labs["potassium"],
            "6.4",
            quote="the 6.4 value was hemolyzed",
            unit=None,
            when=at(1, "23:00"),
            status=FindingStatus.NEEDS_REVIEW,
            edge=EdgeCaseTag.HEMOLYZED_SPECIMEN,
        ),
        lab(data.labs["potassium"], K_REDRAW_VALUE, quote="redraw was 4.4", unit=None, when=K_REDRAW),
    )
    d.h("Recommendations")
    d.p(
        "1. Agree with stopping vancomycin. Suggest narrowing piperacillin-tazobactam when susceptibilities allow.",
        "2. Avoid NSAIDs, IV contrast and other nephrotoxins. Renally dose all medications.",
        "3. Continue holding lisinopril and metformin; reassess at discharge.",
        "4. Daily basic metabolic panel, strict intake and output, daily weight.",
        "5. Nephrology will follow. Thank you for this consult.",
    )
    return d


def transfer_summary(data: ChartData) -> Doc:
    last_day = data.days
    last_draw = data.last_draw_index()
    last_dt = data.draws[last_draw]
    d = Doc("ICU TRANSFER SUMMARY" if last_day <= 3 else f"HOSPITAL DISCHARGE SUMMARY (DAY {last_day})")
    d.p(
        f"Written: {us(at(last_day, '13:30'))}    By: Dr. J. Mock / Dr. B. Example    "
        f"To: {'Hospital Medicine, 5W-08' if last_day <= 3 else 'Primary Care Follow-up'}"
    )
    d.h("ICU course by day")
    course = [
        "Day 1 (11/09): Presented in septic shock from right lower lobe pneumonia. 30 mL/kg crystalloid, "
        "antibiotics within 75 minutes of arrival, norepinephrine from 06:30 with a peak of 0.12 mcg/kg/min at "
        f"09:00. Lactate {data.labs['lactate'].values[0]} rising to {data.labs['lactate'].values[min(1, last_draw)]} "
        f"at 11:00 then falling to {data.labs['lactate'].values[min(3, last_draw)]} by 23:00. Oliguric AKI with "
        f"creatinine peak {data.labs['creatinine'].values[min(2, last_draw)]} mg/dL.",
    ]
    if last_day >= 2:
        course.append(
            "Day 2 (11/10): Blood cultures with Streptococcus pneumoniae. Vancomycin stopped. Vasopressor off at "
            "15:00. Nephrology consulted. Small right parapneumonic effusion, not drained."
        )
    if last_day >= 3:
        course.append(
            "Day 3 (11/11): Narrowed to ceftriaxone. Room air. Lines and Foley removed. Ambulating."
        )
    if last_day > 3:
        course.append(
            f"Days 4-{last_day}: Continued recovery on medical floor 5W-08 on IV ceftriaxone; afebrile, "
            "ambulating independently on room air with normalizing renal function."
        )
    lac, crt = data.labs["lactate"], data.labs["creatinine"]
    i1, i2, i3 = min(1, last_draw), min(2, last_draw), min(3, last_draw)
    d.p(course[0]).annotate(
        lab(lac, lac.values[0], quote=f"Lactate {lac.values[0]}", unit=None, when=data.draws[0]),
        lab(lac, lac.values[i1], quote=f"rising to {lac.values[i1]}", unit=None, when=data.draws[i1]),
        lab(lac, lac.values[i3], quote=f"falling to {lac.values[i3]}", unit=None, when=data.draws[i3]),
        lab(crt, crt.values[i2], quote=f"creatinine peak {crt.values[i2]} mg/dL", when=data.draws[i2]),
    )
    if course[1:]:
        d.p(*course[1:])
    d.h("Diagnoses")
    d.p(
        "Septic shock due to Streptococcus pneumoniae pneumonia with bacteremia (resolved shock). "
        "Acute kidney injury (resolving). Acute hypoxic respiratory failure (resolved). Acute metabolic "
        "encephalopathy (resolved). Thrombocytopenia (resolving). Type 2 diabetes. Hypertension.",
    )
    d.p(
        "Ruled out or not present: meningitis, disseminated intravascular coagulation, heart failure, "
        "MRSA pneumonia, Legionella, influenza, COVID-19, urinary tract infection, urinary obstruction.",
    ).annotate(
        PendingAnswer(
            kind=FindingKind.DIAGNOSIS,
            label="pneumonia",
            code="233604007",
            polarity=Polarity.NEGATED,
            expected_status=FindingStatus.NEEDS_REVIEW,
            quote="MRSA pneumonia",
            edge_case=EdgeCaseTag.QUALIFIED_NEGATION,
        )
    )
    d.h("Most recent results")
    d.p(
        f"{last_dt:%m/%d %H:%M}: {data.lab_str('lactate', last_draw)}, {data.lab_str('creatinine', last_draw)}, "
        f"{data.lab_str('wbc', last_draw)}, {data.lab_str('hemoglobin', last_draw)}, "
        f"{data.lab_str('platelets', last_draw)}, {data.lab_str('sodium', last_draw)}, "
        f"{data.lab_str('potassium', last_draw)}, {data.lab_str('glucose', last_draw)}, "
        f"{data.lab_str('bilirubin', last_draw)}.",
    ).annotate(
        *(
            lab(data.labs[k], data.labs[k].values[last_draw], when=last_dt)
            for k in (
                "lactate",
                "creatinine",
                "wbc",
                "hemoglobin",
                "platelets",
                "sodium",
                "potassium",
                "glucose",
                "bilirubin",
            )
        )
    )
    d.h("Medications at transfer")
    d.p(
        "Ceftriaxone 2 g IV every 24 hours (day 1 = 11/11). Azithromycin completed 11/11. Heparin 5000 units SQ "
        "every 12 hours. Insulin lispro sliding scale. Atorvastatin 40 mg PO nightly.",
        "On hold: lisinopril 20 mg daily, metformin 1000 mg twice daily. Stopped: vancomycin (11/10), "
        "piperacillin-tazobactam (11/10), norepinephrine (11/10), pantoprazole (11/11).",
    )
    d.h("To do on the floor")
    d.p(
        "1. BMP in the morning; restart metformin and lisinopril when creatinine is at baseline.",
        "2. Infectious disease to advise on total antibiotic duration and oral step-down (amoxicillin).",
        "3. Follow final result of blood culture set 2 (no growth at 48 hours).",
        "4. Repeat chest imaging in 6-8 weeks to document resolution (former smoker).",
        "5. Pneumococcal vaccination before discharge.",
    )
    return d


def build_docs(data: ChartData) -> list[Doc]:
    docs: list[Doc] = [
        face_sheet(data),
        ems_run_sheet(),
        ed_nursing(),
        ed_note(data),
        icu_hp(data),
        procedure_note(),
        vitals_page(1, data),
        lab_report(1, data),
        mar_page(1, data),
        nursing_notes(data),
    ]
    if data.days >= 2:
        docs.extend(
            [
                progress_note(2, data),
                vitals_page(2, data),
                lab_report(2, data),
                mar_page(2, data),
                nephrology_consult(data),
                imaging(),
                microbiology(),
            ]
        )
    if data.days >= 3:
        docs.extend(
            [
                progress_note(3, data),
                vitals_page(3, data),
                lab_report(3, data),
                mar_page(3, data),
            ]
        )
    for day in range(4, data.days + 1):
        docs.extend(
            [
                recovery_progress_note(day, data),
                recovery_vitals_page(day, data),
                recovery_lab_report(day, data),
                recovery_mar_page(day, data),
                recovery_nursing_note(day, data),
            ]
        )
    docs.extend([cumulative_labs(data), io_summary(data), transfer_summary(data)])
    return docs


# ---------------------------------------------------------------------------------------------------
# Diagnoses: every mention of a catalog diagnosis is keyed, one item per page, concept and context. The
# catalog defines the scope (doc2fhir only auto-accepts catalog diagnoses); the context is set here by hand,
# not by doc2fhir's own context detector. Every mention was reviewed: all are affirmed diagnoses of the
# patient except the phrases below.
# ---------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class DxContext:
    polarity: Polarity = Polarity.AFFIRMED
    experiencer: Experiencer = Experiencer.PATIENT
    certainty: Certainty = Certainty.CERTAIN
    status: FindingStatus = FindingStatus.ACCEPTED
    edge: EdgeCaseTag | None = None


DX_EXCEPTIONS: dict[str, DxContext] = {
    "History of pneumonia in 2019": DxContext(
        status=FindingStatus.NEEDS_REVIEW, edge=EdgeCaseTag.PAST_HISTORY
    ),
    "Pneumonia in 2019": DxContext(status=FindingStatus.NEEDS_REVIEW, edge=EdgeCaseTag.PAST_HISTORY),
    "MRSA pneumonia": DxContext(
        polarity=Polarity.NEGATED, status=FindingStatus.NEEDS_REVIEW, edge=EdgeCaseTag.QUALIFIED_NEGATION
    ),
}


def _flex(phrase: str) -> str:
    return r"\s+".join(re.escape(w) for w in phrase.split())


@dataclass
class _DxFact:
    page: int
    code: str
    quote: str
    ctx: DxContext
    mentions: list[str] = field(default_factory=list)


def key_diagnoses(pages: list[Page], items: list[AnswerKeyItem]) -> list[AnswerKeyItem]:
    """Answer-key items for catalog diagnoses mentioned on each page that the hand-written items miss."""
    have = {
        (i.page, i.code, i.polarity, i.experiencer, i.certainty, i.expected_status)
        for i in items
        if i.kind is FindingKind.DIAGNOSIS
    }
    out: list[AnswerKeyItem] = []
    for number, page in enumerate(pages, start=1):
        text = "\n".join(t for _, t in page.lines)
        spans = [
            (m.start(), m.end(), ctx, m.group())
            for phrase, ctx in DX_EXCEPTIONS.items()
            for m in re.finditer(_flex(phrase), text)
        ]
        facts: dict[tuple[object, ...], _DxFact] = {}
        for concept in DIAGNOSES:
            code = concept.codings[0].code
            for alias in concept.aliases:
                for m in re.finditer(rf"(?<![A-Za-z]){_flex(alias)}(?![A-Za-z])", text, re.I):
                    # A mention inside an exception phrase takes its context; its quote is the whole phrase.
                    ctx, quote = next(
                        ((c, q) for s, e, c, q in spans if s <= m.start() and m.end() <= e),
                        (DxContext(), m.group()),
                    )
                    key = (number, code, ctx.polarity, ctx.experiencer, ctx.certainty, ctx.status)
                    if key in have:
                        continue
                    facts.setdefault(key, _DxFact(number, code, quote, ctx)).mentions.append(m.group())
        for fact in facts.values():
            out.append(
                AnswerKeyItem(
                    item_id=f"ak-{len(items) + len(out) + 1:05d}",
                    kind=FindingKind.DIAGNOSIS,
                    label=" ".join(fact.mentions[0].split()),
                    code=fact.code,
                    polarity=fact.ctx.polarity,
                    experiencer=fact.ctx.experiencer,
                    certainty=fact.ctx.certainty,
                    expected_status=fact.ctx.status,
                    page=fact.page,
                    quote=fact.quote,
                    edge_case=fact.ctx.edge,
                )
            )
    return out


def generate_chart(
    out: Path = DEFAULT_OUT,
    *,
    days: int = 3,
    seed: int = 42,
    answer_key_out: Path | None = None,
) -> tuple[Path, Path, AnswerKeyDocument]:
    """Generate a deterministic synthetic PDF and its paired AnswerKeyDocument JSON."""
    data = generate_chart_data(days=days, seed=seed)
    pages, items = paginate(build_docs(data))
    items = items + key_diagnoses(pages, items)
    printed = f"Printed {us(at(days, '15:02'))}"
    doc_sha = render(
        pages,
        out,
        title=f"Synthetic {days}-day clinical chart ({ENCOUNTER_ID})",
        printed=printed,
    )
    ak = AnswerKeyDocument(
        metadata=AnswerKeyMetadata(
            document_id=doc_sha,
            filename=out.name,
            days=days,
            seed=seed,
            page_count=len(pages),
            patient_mrn=PATIENT_MRN,
            patient_name=PATIENT_NAME,
            patient_birth_date=PATIENT_DOB,
            encounter_id=ENCOUNTER_ID,
        ),
        items=items,
    )
    ak_path = answer_key_out or out.with_suffix(".answer-key.json")
    ak_path.parent.mkdir(parents=True, exist_ok=True)
    ak_path.write_text(ak.model_dump_json(indent=2, exclude_none=True) + "\n")
    return out, ak_path, ak


def build_chart(
    out: Path = DEFAULT_OUT,
    *,
    days: int = 3,
    seed: int = 42,
    answer_key_out: Path | None = None,
) -> Path:
    """Backward-compatible helper used by scripts/make_samples.py."""
    pdf_path, _, _ = generate_chart(out, days=days, seed=seed, answer_key_out=answer_key_out)
    return pdf_path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="make_chart.py",
        description="Generate a synthetic clinical PDF chart and paired answer-key.json.",
    )
    ap.add_argument("-o", "--output", type=Path, default=DEFAULT_OUT, help="Output PDF path")
    ap.add_argument(
        "--days", type=int, default=3, help="Number of hospital days (default: 3; ~18 for 100+ pages)"
    )
    ap.add_argument("--seed", type=int, default=42, help="Random seed for deterministic generation")
    ap.add_argument(
        "--answer-key",
        type=Path,
        default=None,
        help="Output answer-key.json path (default: <output>.answer-key.json)",
    )
    args = ap.parse_args(argv)
    pdf_path, ak_path, ak = generate_chart(
        args.output, days=args.days, seed=args.seed, answer_key_out=args.answer_key
    )
    print(f"{pdf_path} ({ak.metadata.page_count} pages, {len(ak.items)} answer-key items)")
    print(ak_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
