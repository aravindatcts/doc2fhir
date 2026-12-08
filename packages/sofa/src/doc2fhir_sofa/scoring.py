"""Pure deterministic SOFA-1 (Vincent 1996 / Sepsis-3) and SOFA-2 (JAMA Oct 2025) organ scorers.

Zero I/O, zero network, zero LLM involvement. Every clinical threshold is explicit and tested on exact
boundary values.
"""

from __future__ import annotations

from dataclasses import dataclass

from doc2fhir_sofa.models import SofaGuideline


@dataclass(frozen=True)
class VasopressorState:
    """Peak vasoactive infusion rates (mcg/kg/min) and mechanical circulatory support flags on one day."""

    norepinephrine: float = 0.0
    epinephrine: float = 0.0
    dopamine: float = 0.0
    dobutamine_any: bool = False
    other_vaso_any: bool = False  # vasopressin, phenylephrine, milrinone, angiotensin II, dobutamine
    mcs: bool = False  # VA-ECMO, IABP, Impella, LVAD

    @property
    def any_vasopressor(self) -> bool:
        return (
            self.norepinephrine > 0.0
            or self.epinephrine > 0.0
            or self.dopamine > 0.0
            or self.dobutamine_any
            or self.other_vaso_any
            or self.mcs
        )


def score_respiration_pf(
    pf_ratio_mmhg: float,
    *,
    respiratory_support: bool,
    guideline: SofaGuideline = "sofa-1996-sepsis3",
    ecmo: bool = False,
) -> tuple[int, bool]:
    """Score Respiration from PaO2/FiO2 (mmHg).

    Returns `(score, capped_due_to_missing_support)`.
    """
    if guideline == "sofa-2-2025":
        if ecmo:
            return 4, False
        if pf_ratio_mmhg > 300.0:
            return 0, False
        if pf_ratio_mmhg > 225.0:
            return 1, False
        if pf_ratio_mmhg > 150.0:
            return 2, False
        if not respiratory_support:
            return 2, True
        if pf_ratio_mmhg > 75.0:
            return 3, False
        return 4, False

    # Classic SOFA-1 (Vincent 1996 / Sepsis-3): <400=1, <300=2, <200+support=3, <100+support=4
    if pf_ratio_mmhg >= 400.0:
        return 0, False
    if pf_ratio_mmhg >= 300.0:
        return 1, False
    if pf_ratio_mmhg >= 200.0:
        return 2, False
    if not respiratory_support:
        return 2, True
    if pf_ratio_mmhg >= 100.0:
        return 3, False
    return 4, False


def score_respiration_sf(
    sf_ratio: float,
    *,
    respiratory_support: bool,
    ecmo: bool = False,
) -> tuple[int, bool]:
    """Score Respiration from SpO2/FiO2 ratio (SOFA-2 JAMA 2025 Table 2 / explicit fallback).

    Cutoffs: >300=0, <=300=1, <=250=2, <=200 (+support)=3, <=120 (+support)=4.
    Returns `(score, capped_due_to_missing_support)`.
    """
    if ecmo:
        return 4, False
    if sf_ratio > 300.0:
        return 0, False
    if sf_ratio > 250.0:
        return 1, False
    if sf_ratio > 200.0:
        return 2, False
    if not respiratory_support:
        return 2, True
    if sf_ratio > 120.0:
        return 3, False
    return 4, False


def score_coagulation(
    platelets_10e3_ul: float,
    *,
    guideline: SofaGuideline = "sofa-1996-sepsis3",
) -> int:
    """Score Coagulation / Hemostasis from platelets (10^3/uL)."""
    if guideline == "sofa-2-2025":
        if platelets_10e3_ul > 150.0:
            return 0
        if platelets_10e3_ul > 100.0:
            return 1
        if platelets_10e3_ul > 80.0:
            return 2
        if platelets_10e3_ul > 50.0:
            return 3
        return 4

    # Classic SOFA-1: >=150=0, <150=1, <100=2, <50=3, <20=4
    if platelets_10e3_ul >= 150.0:
        return 0
    if platelets_10e3_ul >= 100.0:
        return 1
    if platelets_10e3_ul >= 50.0:
        return 2
    if platelets_10e3_ul >= 20.0:
        return 3
    return 4


def score_liver(
    bilirubin_mg_dl: float,
    *,
    guideline: SofaGuideline = "sofa-1996-sepsis3",
) -> int:
    """Score Liver from total bilirubin (mg/dL)."""
    if guideline == "sofa-2-2025":
        if bilirubin_mg_dl <= 1.2:
            return 0
        if bilirubin_mg_dl <= 3.0:
            return 1
        if bilirubin_mg_dl <= 6.0:
            return 2
        if bilirubin_mg_dl <= 12.0:
            return 3
        return 4

    # Classic SOFA-1: <1.2=0, 1.2-1.9=1, 2.0-5.9=2, 6.0-11.9=3, >=12.0=4
    if bilirubin_mg_dl < 1.2:
        return 0
    if bilirubin_mg_dl < 2.0:
        return 1
    if bilirubin_mg_dl < 6.0:
        return 2
    if bilirubin_mg_dl < 12.0:
        return 3
    return 4


def score_cardiovascular(
    *,
    min_map_mmhg: float | None,
    vaso: VasopressorState,
    guideline: SofaGuideline = "sofa-1996-sepsis3",
) -> int | None:
    """Score Cardiovascular from lowest MAP (mmHg) and peak vasopressors (mcg/kg/min)."""
    if guideline == "sofa-2-2025":
        if vaso.mcs:
            return 4
        ne_epi = vaso.norepinephrine + vaso.epinephrine
        has_other = vaso.dobutamine_any or vaso.other_vaso_any
        if ne_epi > 0.4 or (ne_epi > 0.2 and has_other) or (ne_epi == 0.0 and vaso.dopamine > 40.0):
            return 4
        if ne_epi > 0.2 or (ne_epi > 0.0 and has_other) or (ne_epi == 0.0 and vaso.dopamine > 20.0):
            return 3
        if ne_epi > 0.0 or vaso.dopamine > 0.0 or has_other:
            return 2
        if min_map_mmhg is None:
            return None
        return 1 if min_map_mmhg < 70.0 else 0

    # Classic SOFA-1 (Vincent 1996 / Sepsis-3)
    if vaso.dopamine > 15.0 or vaso.epinephrine > 0.1 or vaso.norepinephrine > 0.1:
        return 4
    if vaso.dopamine > 5.0 or vaso.epinephrine > 0.0 or vaso.norepinephrine > 0.0:
        return 3
    if vaso.dopamine > 0.0 or vaso.dobutamine_any:
        return 2
    if min_map_mmhg is None:
        return None
    return 1 if min_map_mmhg < 70.0 else 0


def score_cns(
    gcs_total: int | None,
    *,
    delirium_drug: bool = False,
    guideline: SofaGuideline = "sofa-1996-sepsis3",
) -> int | None:
    """Score Central Nervous System / Brain from Glasgow Coma Scale (3-15) and delirium treatment."""
    if guideline == "sofa-2-2025":
        if gcs_total is None:
            return 1 if delirium_drug else None
        if gcs_total >= 15:
            return 1 if delirium_drug else 0
        if gcs_total >= 13:
            return 1
        if gcs_total >= 9:
            return 2
        if gcs_total >= 6:
            return 3
        return 4

    # Classic SOFA-1: 15=0, 13-14=1, 10-12=2, 6-9=3, <6=4
    if gcs_total is None:
        return None
    if gcs_total >= 15:
        return 0
    if gcs_total >= 13:
        return 1
    if gcs_total >= 10:
        return 2
    if gcs_total >= 6:
        return 3
    return 4


def score_renal(
    *,
    creatinine_mg_dl: float | None,
    urine_output_ml_day: float | None = None,
    rrt: bool = False,
    guideline: SofaGuideline = "sofa-1996-sepsis3",
) -> int | None:
    """Score Renal / Kidney from serum creatinine (mg/dL), 24h urine output (mL/day), and RRT."""
    scores: list[int] = []
    if guideline == "sofa-2-2025":
        if rrt:
            scores.append(4)
        if creatinine_mg_dl is not None:
            if creatinine_mg_dl <= 1.2:
                scores.append(0)
            elif creatinine_mg_dl <= 2.0:
                scores.append(1)
            elif creatinine_mg_dl <= 3.5:
                scores.append(2)
            else:
                scores.append(3)
        if urine_output_ml_day is not None:
            if urine_output_ml_day < 200.0:
                scores.append(4)
            elif urine_output_ml_day < 500.0:
                scores.append(3)
            else:
                scores.append(0)
        return max(scores) if scores else None

    # Classic SOFA-1: Cr (<1.2=0, 1.2-1.9=1, 2.0-3.4=2, 3.5-4.9=3, >=5.0=4) or UO (<500=3, <200=4)
    if creatinine_mg_dl is not None:
        if creatinine_mg_dl < 1.2:
            scores.append(0)
        elif creatinine_mg_dl < 2.0:
            scores.append(1)
        elif creatinine_mg_dl < 3.5:
            scores.append(2)
        elif creatinine_mg_dl < 5.0:
            scores.append(3)
        else:
            scores.append(4)
    if urine_output_ml_day is not None:
        if urine_output_ml_day < 200.0:
            scores.append(4)
        elif urine_output_ml_day < 500.0:
            scores.append(3)
        else:
            scores.append(0)
    return max(scores) if scores else None
