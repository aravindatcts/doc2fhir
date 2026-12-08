"""Clinical terminology tables (LOINC, RxNorm, SNOMED CT) and exact UCUM unit conversions for SOFA."""

from __future__ import annotations

from doc2fhir_sofa.models import OrganSystem, SofaGuideline

LOINC = "http://loinc.org"
RXNORM = "http://www.nlm.nih.gov/research/umls/rxnorm"
SNOMED = "http://snomed.info/sct"

# LOINC code sets per SOFA clinical metric.
LOINC_PAO2_FIO2 = frozenset({"50984-4"})
LOINC_PAO2 = frozenset({"2703-7", "19255-9"})
LOINC_FIO2 = frozenset({"3150-0", "19994-3", "71835-3"})
LOINC_SPO2 = frozenset({"59408-5", "2708-6", "20564-1"})
LOINC_PLATELETS = frozenset({"777-3", "26515-7", "49497-1"})
LOINC_BILIRUBIN_TOTAL = frozenset({"1975-2", "14631-6", "42719-5"})
LOINC_MAP = frozenset({"8478-0", "8496-2"})
LOINC_SYSTOLIC_BP = frozenset({"8480-6"})
LOINC_DIASTOLIC_BP = frozenset({"8462-4"})
LOINC_GCS_TOTAL = frozenset({"9269-2"})
LOINC_CREATININE = frozenset({"2160-0", "14682-9", "38483-4"})
LOINC_URINE_OUTPUT_24H = frozenset({"9192-6", "3167-4", "19153-6"})
LOINC_BODY_WEIGHT = frozenset({"29463-7", "3141-9"})

# RxNorm ingredient codes for vasopressors / inotropes (checked against RxNav).
RXNORM_NOREPINEPHRINE = frozenset({"7512"})
RXNORM_EPINEPHRINE = frozenset({"3992"})
RXNORM_DOPAMINE = frozenset({"3628"})
RXNORM_DOBUTAMINE = frozenset({"3616"})
RXNORM_VASOPRESSIN = frozenset({"11149"})
RXNORM_PHENYLEPHRINE = frozenset({"8163"})
RXNORM_MILRINONE = frozenset({"6980"})
RXNORM_ANGIOTENSIN_II = frozenset({"1999071"})
RXNORM_OTHER_VASO = (
    RXNORM_DOBUTAMINE | RXNORM_VASOPRESSIN | RXNORM_PHENYLEPHRINE | RXNORM_MILRINONE | RXNORM_ANGIOTENSIN_II
)

# RxNorm ingredient codes for common ICU delirium pharmacotherapy (SOFA-2 Brain >= 1):
# haloperidol, quetiapine, olanzapine, risperidone.
RXNORM_DELIRIUM_DRUGS = frozenset({"5093", "51272", "35827", "61381"})

# SNOMED CT codes for organ-support procedures / observations.
SNOMED_RESPIRATORY_SUPPORT = frozenset(
    {
        "40617009",  # Artificial respiration / mechanical ventilation
        "112798008",  # Endotracheal intubation
        "428311008",  # Non-invasive ventilation
        "47545007",  # Continuous positive airway pressure (CPAP)
        "243147009",  # Controlled ventilation
        "26763009",  # Endotracheal intubation
        "426854004",  # High-flow oxygen therapy (HFNC)
    }
)
SNOMED_ECMO = frozenset({"233573008", "265764009"})
SNOMED_MCS = frozenset({"233573008", "233575001", "232967006"})  # VA-ECMO, IABP, VAD/Impella
SNOMED_RRT = frozenset(
    {
        "302497006",  # Hemodialysis
        "714749008",  # Continuous renal replacement therapy (CRRT)
        "233581006",  # Continuous venovenous hemofiltration
        "265764009",  # Renal dialysis
    }
)

# Exact physical / molar unit conversions (UCUM / printed forms -> canonical SOFA units).
BILIRUBIN_UMOL_PER_MG_DL = 17.104
CREATININE_UMOL_PER_MG_DL = 88.42
MMHG_PER_KPA = 7.50062
KG_PER_LB = 0.45359237

ORGAN_DISPLAY_NAMES: dict[SofaGuideline, dict[OrganSystem, str]] = {
    "sofa-1996-sepsis3": {
        "respiration": "Respiration",
        "coagulation": "Coagulation",
        "liver": "Liver",
        "cardiovascular": "Cardiovascular",
        "cns": "Central Nervous System",
        "renal": "Renal",
    },
    "sofa-2-2025": {
        "respiration": "Respiratory",
        "coagulation": "Hemostasis",
        "liver": "Liver",
        "cardiovascular": "Cardiovascular",
        "cns": "Brain",
        "renal": "Kidney",
    },
}


def organ_display_name(guideline: SofaGuideline, organ: OrganSystem) -> str:
    return ORGAN_DISPLAY_NAMES[guideline][organ]


def _norm_unit(unit: str | None) -> str:
    if not unit:
        return ""
    return unit.strip().lower().replace(" ", "").replace("μ", "u").replace("µ", "u")


def to_platelets_10e3_ul(value: float, unit: str | None) -> float | None:
    """Convert platelet count to 10^3/uL (= 10^9/L)."""
    u = _norm_unit(unit)
    if u in ("10*3/ul", "10^3/ul", "k/ul", "10*9/l", "10^9/l", "x10^3/ul", "x10*3/ul", "thou/ul", "/nl"):
        return value
    if u in ("/ul", "/mm3", "1/ul"):
        return value / 1000.0
    return None


def to_bilirubin_mg_dl(value: float, unit: str | None) -> float | None:
    """Convert total bilirubin to mg/dL."""
    u = _norm_unit(unit)
    if u in ("mg/dl", "mg/100ml"):
        return value
    if u in ("umol/l", "mcmol/l"):
        return value / BILIRUBIN_UMOL_PER_MG_DL
    return None


def to_creatinine_mg_dl(value: float, unit: str | None) -> float | None:
    """Convert serum creatinine to mg/dL."""
    u = _norm_unit(unit)
    if u in ("mg/dl", "mg/100ml"):
        return value
    if u in ("umol/l", "mcmol/l"):
        return value / CREATININE_UMOL_PER_MG_DL
    return None


def to_mmhg(value: float, unit: str | None) -> float | None:
    """Convert pressure (PaO2 or MAP) to mmHg."""
    u = _norm_unit(unit)
    if u in ("mm[hg]", "mmhg"):
        return value
    if u == "kpa":
        return value * MMHG_PER_KPA
    return None


def to_fio2_fraction(value: float, unit: str | None) -> float | None:
    """Normalize FiO2 to a fraction in [0.21, 1.0]. Rejects out-of-range values."""
    u = _norm_unit(unit)
    if u == "%":
        frac = value / 100.0
    elif u in ("", "1", "{fraction}", "ratio"):
        frac = value / 100.0 if value > 1.0 else value
    else:
        return None
    if 0.20 <= frac <= 1.0:
        return frac
    return None


def to_weight_kg(value: float, unit: str | None) -> float | None:
    """Convert body weight to kilograms."""
    u = _norm_unit(unit)
    if u in ("kg", "kilogram", "kilograms"):
        return value if value > 0 else None
    if u in ("[lb_av]", "lb", "lbs", "pound", "pounds"):
        return value * KG_PER_LB if value > 0 else None
    return None


def to_urine_ml_per_day(value: float, unit: str | None) -> float | None:
    """Convert 24-hour urine output to mL/day."""
    u = _norm_unit(unit)
    if u in ("ml/d", "ml/24h", "ml/day", "ml"):
        return value if value >= 0 else None
    if u in ("l/d", "l/24h", "l/day"):
        return value * 1000.0 if value >= 0 else None
    return None


def to_vasopressor_mcg_kg_min(
    value: float,
    unit: str | None,
    *,
    weight_kg: float | None = None,
) -> tuple[float | None, bool]:
    """Convert vasopressor infusion rate to mcg/kg/min.

    Returns `(rate_mcg_kg_min, weight_normalized)`. Never invents a default body weight (ADR 0003).
    """
    if value < 0:
        return None, False
    u = _norm_unit(unit)
    if u in ("ug/kg/min", "mcg/kg/min", "ug/(kg.min)"):
        return value, False
    if u in ("mg/kg/min", "mg/(kg.min)"):
        return value * 1000.0, False
    if u in ("ug/kg/h", "ug/kg/hr", "mcg/kg/h", "mcg/kg/hr"):
        return value / 60.0, False
    if u in ("ug/min", "mcg/min"):
        if weight_kg is not None and weight_kg > 0:
            return value / weight_kg, True
        return None, False
    if u in ("mg/min",):
        if weight_kg is not None and weight_kg > 0:
            return (value * 1000.0) / weight_kg, True
        return None, False
    return None, False
