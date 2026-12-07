"""Small concept catalog: how terms are written in documents -> standard codes and UCUM units.

Scope is deliberately small (common labs, vitals, a few diagnoses, the medications of the synthetic charts).
Codes are widely used LOINC / SNOMED CT codes, but this catalog has NOT been verified against an official
terminology release: verify before any non-synthetic use. RxNorm ingredient codes were checked against RxNav
(all current, not suppressed) on 2026-12-06. Anything not in the catalog is reported, never guessed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from doc2fhir_contracts import Coding, FindingKind

LOINC = "http://loinc.org"
SNOMED = "http://snomed.info/sct"
ICD10CM = "http://hl7.org/fhir/sid/icd-10-cm"
UCUM = "http://unitsofmeasure.org"
RXNORM = "http://www.nlm.nih.gov/research/umls/rxnorm"


@dataclass(frozen=True)
class MeasurementConcept:
    key: str
    kind: FindingKind  # LAB or VITAL
    aliases: tuple[str, ...]
    # UCUM unit -> LOINC coding. Different units can imply different LOINC codes (mass vs moles).
    codes_by_ucum: dict[str, Coding]
    default_ucum: str | None = None  # used when the document states no unit


@dataclass(frozen=True)
class DiagnosisConcept:
    key: str
    aliases: tuple[str, ...]
    codings: tuple[Coding, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class MedicationConcept:
    key: str
    aliases: tuple[str, ...]
    codings: tuple[Coding, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class ProcedureConcept:
    key: str
    aliases: tuple[str, ...]
    codings: tuple[Coding, ...] = field(default_factory=tuple)


def _loinc(code: str, display: str) -> Coding:
    return Coding(system=LOINC, code=code, display=display)


# Unit as written (lower-cased, spaces removed) -> UCUM code.
UNIT_TO_UCUM: dict[str, str] = {
    "mmol/l": "mmol/L",
    "meq/l": "meq/L",
    "mg/dl": "mg/dL",
    "g/dl": "g/dL",
    "umol/l": "umol/L",
    "µmol/l": "umol/L",
    "μmol/l": "umol/L",
    "k/ul": "10*3/uL",
    "x10^3/ul": "10*3/uL",
    "10^3/ul": "10*3/uL",
    "x10*3/ul": "10*3/uL",
    "10*3/ul": "10*3/uL",
    "thou/ul": "10*3/uL",
    "bpm": "/min",
    "/min": "/min",
    "breaths/min": "/min",
    "beats/min": "/min",
    "%": "%",
    "mmhg": "mm[Hg]",
    "°c": "Cel",
    "c": "Cel",
    "degc": "Cel",
    "°f": "[degF]",
    "f": "[degF]",
    "degf": "[degF]",
}


def to_ucum(unit: str | None) -> str | None:
    if unit is None:
        return None
    return UNIT_TO_UCUM.get(unit.replace(" ", "").lower())


MEASUREMENTS: tuple[MeasurementConcept, ...] = (
    MeasurementConcept(
        "lactate",
        FindingKind.LAB,
        ("lactic acid", "lactate"),
        {
            "mmol/L": _loinc("2524-7", "Lactate [Moles/volume] in Serum or Plasma"),
            "meq/L": _loinc("2524-7", "Lactate [Moles/volume] in Serum or Plasma"),
        },
    ),
    MeasurementConcept(
        "creatinine",
        FindingKind.LAB,
        ("creatinine", "creat"),
        {
            "mg/dL": _loinc("2160-0", "Creatinine [Mass/volume] in Serum or Plasma"),
            "umol/L": _loinc("14682-9", "Creatinine [Moles/volume] in Serum or Plasma"),
        },
    ),
    MeasurementConcept(
        "platelets",
        FindingKind.LAB,
        ("platelet count", "platelets", "plt"),
        {"10*3/uL": _loinc("777-3", "Platelets [#/volume] in Blood by Automated count")},
    ),
    MeasurementConcept(
        "bilirubin_total",
        FindingKind.LAB,
        ("total bilirubin", "bilirubin, total", "bilirubin total", "t. bili", "bilirubin"),
        {"mg/dL": _loinc("1975-2", "Bilirubin.total [Mass/volume] in Serum or Plasma")},
    ),
    MeasurementConcept(
        "wbc",
        FindingKind.LAB,
        ("white blood cell count", "wbc"),
        {"10*3/uL": _loinc("6690-2", "Leukocytes [#/volume] in Blood by Automated count")},
    ),
    MeasurementConcept(
        "sodium",
        FindingKind.LAB,
        ("sodium",),
        {
            "mmol/L": _loinc("2951-2", "Sodium [Moles/volume] in Serum or Plasma"),
            "meq/L": _loinc("2951-2", "Sodium [Moles/volume] in Serum or Plasma"),
        },
    ),
    MeasurementConcept(
        "potassium",
        FindingKind.LAB,
        ("potassium",),
        {
            "mmol/L": _loinc("2823-3", "Potassium [Moles/volume] in Serum or Plasma"),
            "meq/L": _loinc("2823-3", "Potassium [Moles/volume] in Serum or Plasma"),
        },
    ),
    MeasurementConcept(
        "hemoglobin",
        FindingKind.LAB,
        ("hemoglobin", "hgb"),
        {"g/dL": _loinc("718-7", "Hemoglobin [Mass/volume] in Blood")},
    ),
    MeasurementConcept(
        "glucose",
        FindingKind.LAB,
        ("glucose",),
        {"mg/dL": _loinc("2345-7", "Glucose [Mass/volume] in Serum or Plasma")},
    ),
    MeasurementConcept(
        "heart_rate",
        FindingKind.VITAL,
        ("heart rate", "pulse", "hr"),
        {"/min": _loinc("8867-4", "Heart rate")},
        default_ucum="/min",
    ),
    MeasurementConcept(
        "respiratory_rate",
        FindingKind.VITAL,
        ("respiratory rate", "resp rate", "rr"),
        {"/min": _loinc("9279-1", "Respiratory rate")},
        default_ucum="/min",
    ),
    MeasurementConcept(
        "body_temperature",
        FindingKind.VITAL,
        ("temperature", "temp"),
        {"Cel": _loinc("8310-5", "Body temperature"), "[degF]": _loinc("8310-5", "Body temperature")},
    ),
    MeasurementConcept(
        "mean_arterial_pressure",
        FindingKind.VITAL,
        ("mean arterial pressure", "map"),
        {"mm[Hg]": _loinc("8478-0", "Mean blood pressure")},
        default_ucum="mm[Hg]",
    ),
    MeasurementConcept(
        "spo2",
        FindingKind.VITAL,
        ("oxygen saturation", "o2 sat", "spo2"),
        {"%": _loinc("59408-5", "Oxygen saturation in Arterial blood by Pulse oximetry")},
        default_ucum="%",
    ),
    MeasurementConcept(
        "gcs_total",
        FindingKind.VITAL,
        ("glasgow coma scale", "gcs"),
        {"{score}": _loinc("9269-2", "Glasgow coma score total")},
        default_ucum="{score}",
    ),
)

# Blood pressure "120/80" is split into two findings.
SYSTOLIC_BP = _loinc("8480-6", "Systolic blood pressure")
DIASTOLIC_BP = _loinc("8462-4", "Diastolic blood pressure")
BP_ALIASES: tuple[str, ...] = ("blood pressure", "bp")

DIAGNOSES: tuple[DiagnosisConcept, ...] = (
    DiagnosisConcept(
        "septic_shock",
        ("septic shock",),
        (Coding(system=SNOMED, code="76571007", display="Septic shock"),),
    ),
    DiagnosisConcept(
        "sepsis",
        ("sepsis",),
        (Coding(system=SNOMED, code="91302008", display="Sepsis"),),
    ),
    DiagnosisConcept(
        "pneumonia",
        ("pneumonia",),
        (Coding(system=SNOMED, code="233604007", display="Pneumonia"),),
    ),
    DiagnosisConcept(
        "acute_kidney_injury",
        ("acute kidney injury", "aki"),
        (Coding(system=SNOMED, code="14669001", display="Acute renal failure syndrome"),),
    ),
    DiagnosisConcept(
        "acute_respiratory_failure",
        ("acute respiratory failure",),
        (Coding(system=SNOMED, code="65710008", display="Acute respiratory failure"),),
    ),
)


def _alias_hit(alias: str, text: str) -> bool:
    return re.search(rf"(?<![A-Za-z]){re.escape(alias)}(?![A-Za-z])", text, re.I) is not None


def lookup_measurement(*texts: str | None) -> MeasurementConcept | None:
    """Catalog concept whose alias appears in any of the texts (longest alias wins)."""
    best: tuple[int, MeasurementConcept] | None = None
    for text in texts:
        if not text:
            continue
        for concept in MEASUREMENTS:
            for alias in concept.aliases:
                if _alias_hit(alias, text) and (best is None or len(alias) > best[0]):
                    best = (len(alias), concept)
    return best[1] if best else None


@dataclass(frozen=True)
class LabelHit:
    """A measurement label written in a text: offsets into that text and its concept."""

    start: int
    end: int
    concept: MeasurementConcept | None  # None: a blood-pressure label ("BP")

    @property
    def key(self) -> str:
        return self.concept.key if self.concept is not None else "blood_pressure"


_LABEL_PATTERNS: tuple[tuple[re.Pattern[str], MeasurementConcept | None], ...] = tuple(
    (re.compile(rf"(?<![A-Za-z]){re.escape(alias)}(?![A-Za-z])", re.I), concept)
    for concept, aliases in [*((c, c.aliases) for c in MEASUREMENTS), (None, BP_ALIASES)]
    for alias in aliases
)


def nearest_measurement_label(text: str) -> LabelHit | None:
    """The measurement label that ends closest to the end of `text` (longest alias on a tie).

    Given the text in front of a value on its line, this is the label the value belongs to."""
    best: LabelHit | None = None
    for pattern, concept in _LABEL_PATTERNS:
        for m in pattern.finditer(text):
            better = best is None or (m.end(), m.end() - m.start()) > (best.end, best.end - best.start)
            if better:
                best = LabelHit(m.start(), m.end(), concept)
    return best


def is_blood_pressure(*texts: str | None) -> bool:
    return any(t and any(_alias_hit(a, t) for a in BP_ALIASES) for t in texts)


@dataclass(frozen=True)
class DiagnosisTerm:
    """Where a catalog diagnosis is named in a text (offsets into that text)."""

    start: int
    end: int
    concept: DiagnosisConcept


def find_diagnosis_term(text: str) -> DiagnosisTerm | None:
    """The longest catalog diagnosis alias written in `text` (any spacing or case), with its position."""
    best: DiagnosisTerm | None = None
    for concept in DIAGNOSES:
        for alias in concept.aliases:
            words = r"\s+".join(re.escape(w) for w in alias.split())
            for m in re.finditer(rf"(?<![A-Za-z]){words}(?![A-Za-z])", text, re.I):
                if best is None or m.end() - m.start() > best.end - best.start:
                    best = DiagnosisTerm(m.start(), m.end(), concept)
    return best


# --------------------------------------------------------------------------- medications


def _rx(code: str, display: str) -> Coding:
    return Coding(system=RXNORM, code=code, display=display)


# RxNorm ingredient (IN) or multiple-ingredient (MIN) concepts, checked on RxNav 2026-12-06.
MEDICATIONS: tuple[MedicationConcept, ...] = (
    MedicationConcept(
        "norepinephrine", ("norepinephrine", "noradrenaline", "levophed"), (_rx("7512", "norepinephrine"),)
    ),
    MedicationConcept(
        "piperacillin_tazobactam",
        (
            "piperacillin-tazobactam",
            "piperacillin/tazobactam",
            "piperacillin tazobactam",
            "pip-tazo",
            "zosyn",
        ),
        (_rx("74169", "piperacillin / tazobactam"),),
    ),
    MedicationConcept("vancomycin", ("vancomycin",), (_rx("11124", "vancomycin"),)),
    MedicationConcept("azithromycin", ("azithromycin",), (_rx("18631", "azithromycin"),)),
    MedicationConcept("ceftriaxone", ("ceftriaxone",), (_rx("2193", "ceftriaxone"),)),
    MedicationConcept("heparin", ("heparin",), (_rx("5224", "heparin"),)),
    MedicationConcept("insulin_lispro", ("insulin lispro",), (_rx("86009", "insulin lispro"),)),
    MedicationConcept("pantoprazole", ("pantoprazole",), (_rx("40790", "pantoprazole"),)),
    MedicationConcept("atorvastatin", ("atorvastatin",), (_rx("83367", "atorvastatin"),)),
    MedicationConcept("lisinopril", ("lisinopril",), (_rx("29046", "lisinopril"),)),
    MedicationConcept("metformin", ("metformin",), (_rx("6809", "metformin"),)),
    MedicationConcept("acetaminophen", ("acetaminophen", "paracetamol"), (_rx("161", "acetaminophen"),)),
    MedicationConcept(
        "lactated_ringers",
        ("lactated ringer's", "lactated ringers", "ringer's lactate"),
        (_rx("1008377", "calcium chloride / lactate / potassium chloride / sodium chloride"),),
    ),
)

# Dose and rate units as written -> UCUM. "units" (heparin, insulin) is deliberately absent: USP units and
# international units are not the same thing, so the unit is kept as written without a UCUM code.
DOSE_UNIT_TO_UCUM: dict[str, str] = {
    "mg": "mg",
    "g": "g",
    "mcg": "ug",
    "ug": "ug",
    "ml": "mL",
    "l": "L",
    "meq": "meq",
    "mcg/kg/min": "ug/kg/min",
    "mcg/min": "ug/min",
    "mg/h": "mg/h",
    "mg/hr": "mg/h",
    "ml/h": "mL/h",
    "ml/hr": "mL/h",
}
# Kept as written, no UCUM code (UCUM "U" is the enzyme unit, not a USP or international unit).
DOSE_UNITS_AS_WRITTEN: tuple[str, ...] = (*DOSE_UNIT_TO_UCUM, "units/h", "units/hr", "units", "unit")


def dose_to_ucum(unit: str | None) -> str | None:
    if unit is None:
        return None
    return DOSE_UNIT_TO_UCUM.get(unit.replace(" ", "").lower())


def _alias_pattern(alias: str) -> str:
    """Any spacing or case; a straight or curly apostrophe (PDF text layers vary)."""
    parts = []
    for w in alias.split():
        parts.append(re.escape(w).replace("'", "['\u2019]"))
    return r"\s+".join(parts)


@dataclass(frozen=True)
class MedicationTerm:
    start: int
    end: int
    concept: MedicationConcept


def find_medication_term(text: str) -> MedicationTerm | None:
    """The longest catalog medication alias written in `text`, with its position."""
    best: MedicationTerm | None = None
    for concept in MEDICATIONS:
        for alias in concept.aliases:
            for m in re.finditer(rf"(?<![A-Za-z]){_alias_pattern(alias)}(?![A-Za-z])", text, re.I):
                if best is None or m.end() - m.start() > best.end - best.start:
                    best = MedicationTerm(m.start(), m.end(), concept)
    return best


# SNOMED CT procedures (each code checked active in the International Edition, 2026-07).
def _sct(code: str, display: str) -> Coding:
    return Coding(system=SNOMED, code=code, display=display)


PROCEDURES: tuple[ProcedureConcept, ...] = (
    ProcedureConcept(
        "central_venous_catheter",
        ("central venous catheter", "central venous line", "central line", "cvc"),
        (_sct("233527006", "Central venous cannula insertion"),),
    ),
    ProcedureConcept(
        "arterial_line",
        ("arterial line", "arterial catheter", "art line", "a-line"),
        (_sct("392247006", "Insertion of catheter into artery"),),
    ),
    ProcedureConcept(
        "urinary_catheter",
        ("foley catheter", "foley", "indwelling urinary catheter", "urinary catheter"),
        (_sct("410024004", "Insertion of catheter into urinary bladder"),),
    ),
    ProcedureConcept(
        "endotracheal_intubation",
        ("endotracheal intubation", "intubation", "intubated"),
        (_sct("112798008", "Insertion of endotracheal tube"),),
    ),
    ProcedureConcept("bronchoscopy", ("bronchoscopy",), (_sct("10847001", "Bronchoscopy"),)),
)


@dataclass(frozen=True)
class ProcedureTerm:
    start: int
    end: int
    concept: ProcedureConcept


def find_procedure_term(text: str) -> ProcedureTerm | None:
    """The longest catalog procedure alias written in `text`, with its position."""
    best: ProcedureTerm | None = None
    for concept in PROCEDURES:
        for alias in concept.aliases:
            for m in re.finditer(rf"(?<![A-Za-z]){_alias_pattern(alias)}(?![A-Za-z])", text, re.I):
                if best is None or m.end() - m.start() > best.end - best.start:
                    best = ProcedureTerm(m.start(), m.end(), concept)
    return best
