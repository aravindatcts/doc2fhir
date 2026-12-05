"""Small concept catalog: how terms are written in documents -> standard codes and UCUM units.

Scope is deliberately small (common labs, vitals and a few diagnoses). Codes are widely used LOINC /
SNOMED CT codes, but this catalog has NOT been verified against an official terminology release:
verify before any non-synthetic use. Anything not in the catalog is reported, never guessed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from doc2fhir_contracts import Coding, FindingKind

LOINC = "http://loinc.org"
SNOMED = "http://snomed.info/sct"
ICD10CM = "http://hl7.org/fhir/sid/icd-10-cm"
UCUM = "http://unitsofmeasure.org"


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
