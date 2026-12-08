"""Exhaustive clinical boundary-value & unit-conversion tests for SOFA-1 and SOFA-2 organ scorers."""

from __future__ import annotations

import pytest
from doc2fhir_sofa.codes import (
    to_bilirubin_mg_dl,
    to_creatinine_mg_dl,
    to_fio2_fraction,
    to_mmhg,
    to_platelets_10e3_ul,
    to_urine_ml_per_day,
    to_vasopressor_mcg_kg_min,
    to_weight_kg,
)
from doc2fhir_sofa.scoring import (
    VasopressorState,
    score_cardiovascular,
    score_cns,
    score_coagulation,
    score_liver,
    score_renal,
    score_respiration_pf,
    score_respiration_sf,
)


@pytest.mark.parametrize(
    ("pf", "support", "expected_score", "expected_capped"),
    [
        (450.0, False, 0, False),
        (400.0, False, 0, False),
        (399.9, False, 1, False),
        (300.0, False, 1, False),
        (299.9, False, 2, False),
        (200.0, False, 2, False),
        (199.9, False, 2, True),  # capped at 2 without respiratory support
        (95.0, False, 2, True),  # capped at 2 without respiratory support
        (199.9, True, 3, False),
        (100.0, True, 3, False),
        (99.9, True, 4, False),
    ],
)
def test_sofa1_respiration_boundaries(
    pf: float, support: bool, expected_score: int, expected_capped: bool
) -> None:
    assert score_respiration_pf(pf, respiratory_support=support, guideline="sofa-1996-sepsis3") == (
        expected_score,
        expected_capped,
    )


@pytest.mark.parametrize(
    ("pf", "support", "ecmo", "expected_score", "expected_capped"),
    [
        (301.0, False, False, 0, False),
        (300.0, False, False, 1, False),
        (226.0, False, False, 1, False),
        (225.0, False, False, 2, False),
        (150.0, False, False, 2, True),
        (150.0, True, False, 3, False),
        (76.0, True, False, 3, False),
        (75.0, True, False, 4, False),
        (400.0, True, True, 4, False),  # ECMO -> 4
    ],
)
def test_sofa2_respiration_pf_boundaries(
    pf: float, support: bool, ecmo: bool, expected_score: int, expected_capped: bool
) -> None:
    assert score_respiration_pf(pf, respiratory_support=support, guideline="sofa-2-2025", ecmo=ecmo) == (
        expected_score,
        expected_capped,
    )


@pytest.mark.parametrize(
    ("sf", "support", "expected_score", "expected_capped"),
    [
        (301.0, False, 0, False),
        (300.0, False, 1, False),
        (250.0, False, 2, False),
        (200.0, False, 2, True),
        (200.0, True, 3, False),
        (120.0, True, 4, False),
    ],
)
def test_respiration_sf_boundaries(
    sf: float, support: bool, expected_score: int, expected_capped: bool
) -> None:
    assert score_respiration_sf(sf, respiratory_support=support) == (expected_score, expected_capped)


@pytest.mark.parametrize(
    ("plt", "sofa1", "sofa2"),
    [
        (151.0, 0, 0),
        (150.0, 0, 1),  # SOFA-1 >=150 is 0; SOFA-2 <=150 is 1
        (149.9, 1, 1),
        (100.0, 1, 2),
        (99.9, 2, 2),
        (80.0, 2, 3),
        (50.0, 2, 4),
        (49.9, 3, 4),
        (20.0, 3, 4),
        (19.9, 4, 4),
    ],
)
def test_coagulation_boundaries(plt: float, sofa1: int, sofa2: int) -> None:
    assert score_coagulation(plt, guideline="sofa-1996-sepsis3") == sofa1
    assert score_coagulation(plt, guideline="sofa-2-2025") == sofa2


@pytest.mark.parametrize(
    ("bili", "sofa1", "sofa2"),
    [
        (1.19, 0, 0),
        (1.20, 1, 0),  # SOFA-1 <1.2=0; SOFA-2 <=1.2=0
        (1.99, 1, 1),
        (2.00, 2, 1),
        (3.00, 2, 1),
        (3.01, 2, 2),
        (5.99, 2, 2),
        (6.00, 3, 2),
        (6.01, 3, 3),
        (11.99, 3, 3),
        (12.00, 4, 3),
        (12.01, 4, 4),
    ],
)
def test_liver_boundaries(bili: float, sofa1: int, sofa2: int) -> None:
    assert score_liver(bili, guideline="sofa-1996-sepsis3") == sofa1
    assert score_liver(bili, guideline="sofa-2-2025") == sofa2


def test_cardiovascular_sofa1_and_sofa2_boundaries() -> None:
    empty = VasopressorState()
    assert score_cardiovascular(min_map_mmhg=None, vaso=empty) is None
    assert score_cardiovascular(min_map_mmhg=70.0, vaso=empty) == 0
    assert score_cardiovascular(min_map_mmhg=69.9, vaso=empty) == 1

    # SOFA-1 vasopressor cutoffs
    assert score_cardiovascular(min_map_mmhg=80.0, vaso=VasopressorState(dopamine=5.0)) == 2
    assert score_cardiovascular(min_map_mmhg=80.0, vaso=VasopressorState(dobutamine_any=True)) == 2
    assert score_cardiovascular(min_map_mmhg=80.0, vaso=VasopressorState(dopamine=5.1)) == 3
    assert score_cardiovascular(min_map_mmhg=80.0, vaso=VasopressorState(norepinephrine=0.1)) == 3
    assert score_cardiovascular(min_map_mmhg=80.0, vaso=VasopressorState(epinephrine=0.1)) == 3
    assert score_cardiovascular(min_map_mmhg=80.0, vaso=VasopressorState(norepinephrine=0.11)) == 4
    assert score_cardiovascular(min_map_mmhg=80.0, vaso=VasopressorState(epinephrine=0.11)) == 4
    assert score_cardiovascular(min_map_mmhg=80.0, vaso=VasopressorState(dopamine=15.1)) == 4

    # SOFA-2 summation & MCS cutoffs
    assert (
        score_cardiovascular(
            min_map_mmhg=80.0, vaso=VasopressorState(norepinephrine=0.2), guideline="sofa-2-2025"
        )
        == 2
    )
    assert (
        score_cardiovascular(
            min_map_mmhg=80.0,
            vaso=VasopressorState(norepinephrine=0.15, epinephrine=0.10),
            guideline="sofa-2-2025",
        )
        == 3
    )
    assert (
        score_cardiovascular(
            min_map_mmhg=80.0,
            vaso=VasopressorState(norepinephrine=0.1, other_vaso_any=True),
            guideline="sofa-2-2025",
        )
        == 3
    )
    assert (
        score_cardiovascular(
            min_map_mmhg=80.0,
            vaso=VasopressorState(norepinephrine=0.25, other_vaso_any=True),
            guideline="sofa-2-2025",
        )
        == 4
    )
    assert (
        score_cardiovascular(
            min_map_mmhg=80.0,
            vaso=VasopressorState(norepinephrine=0.41),
            guideline="sofa-2-2025",
        )
        == 4
    )
    assert (
        score_cardiovascular(min_map_mmhg=80.0, vaso=VasopressorState(mcs=True), guideline="sofa-2-2025") == 4
    )


@pytest.mark.parametrize(
    ("gcs", "sofa1", "sofa2"),
    [
        (15, 0, 0),
        (14, 1, 1),
        (13, 1, 1),
        (12, 2, 2),
        (10, 2, 2),
        (9, 3, 2),  # key SOFA-2 update: GCS 9 is 2 instead of 3
        (8, 3, 3),
        (6, 3, 3),
        (5, 4, 4),
        (3, 4, 4),
    ],
)
def test_cns_boundaries(gcs: int, sofa1: int, sofa2: int) -> None:
    assert score_cns(gcs, guideline="sofa-1996-sepsis3") == sofa1
    assert score_cns(gcs, guideline="sofa-2-2025") == sofa2
    assert score_cns(15, delirium_drug=True, guideline="sofa-2-2025") == 1


def test_renal_creatinine_uo_and_rrt_boundaries() -> None:
    assert score_renal(creatinine_mg_dl=None, urine_output_ml_day=None) is None
    assert score_renal(creatinine_mg_dl=1.19) == 0
    assert score_renal(creatinine_mg_dl=1.2) == 1
    assert score_renal(creatinine_mg_dl=2.0) == 2
    assert score_renal(creatinine_mg_dl=3.5) == 3
    assert score_renal(creatinine_mg_dl=5.0) == 4
    # Urine output overrides lower creatinine score
    assert score_renal(creatinine_mg_dl=0.9, urine_output_ml_day=450.0) == 3
    assert score_renal(creatinine_mg_dl=0.9, urine_output_ml_day=180.0) == 4

    # SOFA-2 kidney + RRT
    assert score_renal(creatinine_mg_dl=1.2, guideline="sofa-2-2025") == 0
    assert score_renal(creatinine_mg_dl=2.0, guideline="sofa-2-2025") == 1
    assert score_renal(creatinine_mg_dl=3.5, guideline="sofa-2-2025") == 2
    assert score_renal(creatinine_mg_dl=4.0, guideline="sofa-2-2025") == 3
    assert score_renal(creatinine_mg_dl=1.1, rrt=True, guideline="sofa-2-2025") == 4


def test_unit_conversions_exact_and_safe() -> None:
    assert to_platelets_10e3_ul(120.0, "10*3/uL") == 120.0
    assert to_platelets_10e3_ul(120.0, "10*9/L") == 120.0
    assert to_platelets_10e3_ul(120000.0, "/uL") == 120.0
    assert to_platelets_10e3_ul(120.0, "mg/dL") is None

    assert pytest.approx(to_bilirubin_mg_dl(34.208, "umol/L"), rel=1e-4) == 2.0
    assert pytest.approx(to_creatinine_mg_dl(176.84, "umol/L"), rel=1e-4) == 2.0
    assert pytest.approx(to_mmhg(10.0, "kPa"), rel=1e-4) == 75.0062
    assert to_fio2_fraction(50.0, "%") == 0.5
    assert to_fio2_fraction(0.4, "") == 0.4
    assert to_fio2_fraction(5.0, "%") is None  # impossible FiO2 < 20%
    assert pytest.approx(to_weight_kg(176.37, "[lb_av]"), rel=1e-3) == 80.0
    assert to_urine_ml_per_day(0.4, "L/day") == 400.0

    # Vasopressor conversion never guesses weight
    assert to_vasopressor_mcg_kg_min(0.08, "mcg/kg/min") == (0.08, False)
    assert to_vasopressor_mcg_kg_min(8.0, "mcg/min", weight_kg=None) == (None, False)
    rate, norm = to_vasopressor_mcg_kg_min(8.0, "mcg/min", weight_kg=80.0)
    assert rate == pytest.approx(0.1) and norm is True
