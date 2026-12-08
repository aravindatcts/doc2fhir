"""Calendar-day SOFA aggregator over extracted FHIR R4 clinical data (zero I/O, zero httpx)."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from doc2fhir_sofa.codes import organ_display_name
from doc2fhir_sofa.fhir_extract import (
    DayClinicalData,
    TimedSample,
    bundle_resources,
    derive_maps_from_bp,
    extract_clinical_data,
    wall_clock_minutes,
)
from doc2fhir_sofa.models import (
    ALL_ORGANS,
    BaselineMode,
    DailySofa,
    EvidenceSource,
    OrganScore,
    OrganSystem,
    SofaDataSource,
    SofaEvidence,
    SofaGuideline,
    SofaIssue,
    SofaPatient,
    SofaReport,
    SofaServerSource,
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

MAX_PAIR_MINUTES = 60.0
ROOM_AIR_FIO2 = 0.21


def _pair_with_fio2(
    num_samples: list[TimedSample],
    fio2_samples: list[TimedSample],
) -> list[tuple[TimedSample, TimedSample]]:
    """Pair PaO2 or SpO2 samples with the nearest FiO2 reading within <= 60 minutes (same calendar day)."""
    pairs: list[tuple[TimedSample, TimedSample]] = []
    for num in num_samples:
        t_num = wall_clock_minutes(num.timestamp)
        best: tuple[float, TimedSample] | None = None
        for fi in fio2_samples:
            t_fi = wall_clock_minutes(fi.timestamp)
            if t_num is not None and t_fi is not None:
                diff = abs(t_num - t_fi)
                if diff <= MAX_PAIR_MINUTES and (best is None or diff < best[0]):
                    best = (diff, fi)
            elif num.timestamp == fi.timestamp:
                best = (0.0, fi)
                break
        if best is not None:
            pairs.append((num, best[1]))
    return pairs


def _score_respiration_day(
    day: DayClinicalData,
    *,
    guideline: SofaGuideline,
    allow_spo2_fallback: bool,
    assume_room_air_fio2: bool,
    issues: list[SofaIssue],
) -> OrganScore:
    name = organ_display_name(guideline, "respiration")
    has_support = bool(day.respiratory_support_evidence)
    has_ecmo = bool(day.ecmo_evidence)

    if guideline == "sofa-2-2025" and has_ecmo:
        return OrganScore(
            organ="respiration",
            display_name=name,
            score=4,
            status="measured",
            evidence=[day.ecmo_evidence[0]],
        )

    # 1. Direct PaO2/FiO2 ratio or paired PaO2 + FiO2
    pf_candidates: list[tuple[int, bool, float, list[SofaEvidence]]] = []
    for sample in day.pf_direct:
        sc, capped = score_respiration_pf(
            sample.normalized, respiratory_support=has_support, guideline=guideline, ecmo=has_ecmo
        )
        pf_candidates.append((sc, capped, sample.normalized, [sample.evidence]))
    for pao2, fio2 in _pair_with_fio2(day.pao2, day.fio2):
        ratio = round(pao2.normalized / fio2.normalized, 1)
        sc, capped = score_respiration_pf(
            ratio, respiratory_support=has_support, guideline=guideline, ecmo=has_ecmo
        )
        ratio_ev = SofaEvidence(
            resource_id=pao2.evidence.resource_id,
            resource_type=pao2.evidence.resource_type,
            metric="pao2_fio2_paired",
            value=f"{pao2.normalized:g}/{fio2.normalized:g}",
            unit="mm[Hg]",
            normalized_value=ratio,
            normalized_unit="mm[Hg]",
            timestamp=pao2.timestamp,
            source=pao2.evidence.source,
            finding_id=pao2.evidence.finding_id,
            derived=True,
            citations=pao2.evidence.citations,
        )
        pf_candidates.append((sc, capped, ratio, [ratio_ev, fio2.evidence]))

    if pf_candidates:
        # Worst (highest score, then lowest ratio)
        best_sc, best_capped, _, best_ev = max(pf_candidates, key=lambda c: (c[0], -c[2]))
        if best_capped:
            issues.append(
                SofaIssue(
                    severity="warning",
                    code="respiratory_support_not_documented",
                    message=(
                        f"{day.date}: PaO2/FiO2 qualifies for score >= 3, but respiratory support "
                        "is not documented; capped at 2 per guideline."
                    ),
                    date=day.date,
                    organ="respiration",
                )
            )
        if has_support and best_sc >= 3:
            best_ev = [*best_ev, day.respiratory_support_evidence[0]]
        return OrganScore(
            organ="respiration", display_name=name, score=best_sc, status="measured", evidence=best_ev
        )

    # 2. SpO2/FiO2 (native to SOFA-2, or explicit opt-in fallback on SOFA-1)
    sf_enabled = guideline == "sofa-2-2025" or allow_spo2_fallback
    if sf_enabled and day.spo2:
        sf_candidates: list[tuple[int, bool, float, float, bool, list[SofaEvidence]]] = []
        paired_sf = _pair_with_fio2(day.spo2, day.fio2)
        for spo2, fio2 in paired_sf:
            ratio = round(spo2.normalized / fio2.normalized, 1)
            sc, capped = score_respiration_sf(ratio, respiratory_support=has_support, ecmo=has_ecmo)
            ratio_ev = SofaEvidence(
                resource_id=spo2.evidence.resource_id,
                resource_type=spo2.evidence.resource_type,
                metric="spo2_fio2_paired",
                value=f"{spo2.normalized:g}%/{fio2.normalized:g}",
                unit="ratio",
                normalized_value=ratio,
                normalized_unit="ratio",
                timestamp=spo2.timestamp,
                source=spo2.evidence.source,
                finding_id=spo2.evidence.finding_id,
                derived=True,
                citations=spo2.evidence.citations,
            )
            sf_candidates.append((sc, capped, ratio, spo2.normalized, False, [ratio_ev, fio2.evidence]))

        if not sf_candidates and assume_room_air_fio2:
            for spo2 in day.spo2:
                ratio = round(spo2.normalized / ROOM_AIR_FIO2, 1)
                sc, capped = score_respiration_sf(ratio, respiratory_support=has_support, ecmo=has_ecmo)
                ratio_ev = SofaEvidence(
                    resource_id=spo2.evidence.resource_id,
                    resource_type=spo2.evidence.resource_type,
                    metric="spo2_fio2_room_air",
                    value=f"{spo2.normalized:g}%/0.21",
                    unit="ratio",
                    normalized_value=ratio,
                    normalized_unit="ratio",
                    timestamp=spo2.timestamp,
                    source=spo2.evidence.source,
                    finding_id=spo2.evidence.finding_id,
                    derived=True,
                    citations=spo2.evidence.citations,
                )
                sf_candidates.append((sc, capped, ratio, spo2.normalized, True, [ratio_ev]))

        if sf_candidates:
            best_sc, best_capped, _, best_spo2, used_room_air, best_ev = max(
                sf_candidates, key=lambda c: (c[0], -c[2])
            )
            if guideline == "sofa-1996-sepsis3":
                issues.append(
                    SofaIssue(
                        severity="info",
                        code="respiration_spo2_fallback_used",
                        message=(
                            f"{day.date}: Used SpO2/FiO2 fallback under SOFA-1 because PaO2 was unavailable."
                        ),
                        date=day.date,
                        organ="respiration",
                    )
                )
            if used_room_air:
                issues.append(
                    SofaIssue(
                        severity="info",
                        code="fio2_assumed_room_air",
                        message=(
                            f"{day.date}: FiO2 not documented; assumed room air (0.21) "
                            "per assume_room_air_fio2."
                        ),
                        date=day.date,
                        organ="respiration",
                    )
                )
            if best_spo2 >= 97.0:
                issues.append(
                    SofaIssue(
                        severity="warning",
                        code="spo2_plateau_caveat",
                        message=(
                            f"{day.date}: SpO2 is {best_spo2:g}% (>= 97%); SpO2/FiO2 is less reliable "
                            "on the oxyhemoglobin plateau."
                        ),
                        date=day.date,
                        organ="respiration",
                    )
                )
            if best_capped:
                issues.append(
                    SofaIssue(
                        severity="warning",
                        code="respiratory_support_not_documented",
                        message=(
                            f"{day.date}: SpO2/FiO2 qualifies for score >= 3, but advanced respiratory "
                            "support is not documented; capped at 2."
                        ),
                        date=day.date,
                        organ="respiration",
                    )
                )
            if has_support and best_sc >= 3:
                best_ev = [*best_ev, day.respiratory_support_evidence[0]]
            return OrganScore(
                organ="respiration", display_name=name, score=best_sc, status="measured", evidence=best_ev
            )

    if day.pao2 or (sf_enabled and day.spo2):
        issues.append(
            SofaIssue(
                severity="warning",
                code="fio2_not_documented",
                message=(
                    f"{day.date}: Oxygenation reading present without paired FiO2 within 60 min; "
                    "respiration subscore not computed."
                ),
                date=day.date,
                organ="respiration",
            )
        )
        return OrganScore(
            organ="respiration",
            display_name=name,
            score=None,
            status="insufficient_data",
            reason="fio2_not_documented",
        )

    return OrganScore(organ="respiration", display_name=name, score=None, status="missing")


def _score_coagulation_day(day: DayClinicalData, *, guideline: SofaGuideline) -> OrganScore:
    name = organ_display_name(guideline, "coagulation")
    if not day.platelets:
        return OrganScore(organ="coagulation", display_name=name, score=None, status="missing")
    worst = min(day.platelets, key=lambda s: s.normalized)
    return OrganScore(
        organ="coagulation",
        display_name=name,
        score=score_coagulation(worst.normalized, guideline=guideline),
        status="measured",
        evidence=[worst.evidence],
    )


def _score_liver_day(day: DayClinicalData, *, guideline: SofaGuideline) -> OrganScore:
    name = organ_display_name(guideline, "liver")
    if not day.bilirubin:
        return OrganScore(organ="liver", display_name=name, score=None, status="missing")
    worst = max(day.bilirubin, key=lambda s: s.normalized)
    return OrganScore(
        organ="liver",
        display_name=name,
        score=score_liver(worst.normalized, guideline=guideline),
        status="measured",
        evidence=[worst.evidence],
    )


def _score_cardiovascular_day(
    day: DayClinicalData, *, guideline: SofaGuideline, issues: list[SofaIssue]
) -> OrganScore:
    name = organ_display_name(guideline, "cardiovascular")
    all_maps = [*day.maps, *derive_maps_from_bp(day, issues)]
    lowest_map = min(all_maps, key=lambda s: s.normalized) if all_maps else None

    ne_max = 0.0
    epi_max = 0.0
    dopa_max = 0.0
    dobut_any = False
    other_any = False
    vaso_evidence: list[SofaEvidence] = []
    unconvertible_vaso = False
    weight_norm_used = False

    for vs in day.vasopressors:
        if vs.agent == "dobutamine":
            dobut_any = True
            other_any = True
            vaso_evidence.append(vs.evidence)
        elif vs.agent == "other":
            other_any = True
            vaso_evidence.append(vs.evidence)
        elif vs.rate_mcg_kg_min is not None:
            if vs.weight_normalized:
                weight_norm_used = True
            if vs.agent == "norepinephrine":
                ne_max = max(ne_max, vs.rate_mcg_kg_min)
            elif vs.agent == "epinephrine":
                epi_max = max(epi_max, vs.rate_mcg_kg_min)
            elif vs.agent == "dopamine":
                dopa_max = max(dopa_max, vs.rate_mcg_kg_min)
            vaso_evidence.append(vs.evidence)
        else:
            unconvertible_vaso = True
            issues.append(
                SofaIssue(
                    severity="warning",
                    code="vasopressor_dose_not_weight_based",
                    message=(
                        f"{day.date}: {vs.evidence.resource_id} ({vs.agent}) lacks a weight-based "
                        "mcg/kg/min rate and patient body weight is unavailable; not scored as vasopressor."
                    ),
                    date=day.date,
                    organ="cardiovascular",
                    resource=vs.evidence.resource_id,
                )
            )

    if weight_norm_used:
        issues.append(
            SofaIssue(
                severity="info",
                code="vasopressor_weight_normalized",
                message=f"{day.date}: Normalized vasopressor rate to mcg/kg/min using FHIR body weight.",
                date=day.date,
                organ="cardiovascular",
            )
        )

    vaso = VasopressorState(
        norepinephrine=ne_max,
        epinephrine=epi_max,
        dopamine=dopa_max,
        dobutamine_any=dobut_any,
        other_vaso_any=other_any,
        mcs=bool(day.mcs_evidence),
    )
    sc = score_cardiovascular(
        min_map_mmhg=lowest_map.normalized if lowest_map else None,
        vaso=vaso,
        guideline=guideline,
    )
    if sc is None:
        if unconvertible_vaso:
            return OrganScore(
                organ="cardiovascular",
                display_name=name,
                score=None,
                status="insufficient_data",
                reason="vasopressor_dose_not_weight_based",
            )
        return OrganScore(organ="cardiovascular", display_name=name, score=None, status="missing")

    evidence: list[SofaEvidence] = []
    if guideline == "sofa-2-2025" and day.mcs_evidence:
        evidence.append(day.mcs_evidence[0])
    if vaso_evidence and sc >= 2:
        evidence.extend(vaso_evidence)
    if lowest_map is not None and (not evidence or sc < 2):
        evidence.append(lowest_map.evidence)
    return OrganScore(
        organ="cardiovascular", display_name=name, score=sc, status="measured", evidence=evidence
    )


def _score_cns_day(day: DayClinicalData, *, guideline: SofaGuideline) -> OrganScore:
    name = organ_display_name(guideline, "cns")
    lowest_gcs = min(day.gcs, key=lambda s: s.normalized) if day.gcs else None
    has_delirium = bool(day.delirium_drug_evidence)
    sc = score_cns(
        int(lowest_gcs.normalized) if lowest_gcs is not None else None,
        delirium_drug=has_delirium,
        guideline=guideline,
    )
    if sc is None:
        return OrganScore(organ="cns", display_name=name, score=None, status="missing")
    evidence: list[SofaEvidence] = []
    if lowest_gcs is not None:
        evidence.append(lowest_gcs.evidence)
    if guideline == "sofa-2-2025" and has_delirium and (lowest_gcs is None or lowest_gcs.normalized >= 15):
        evidence.append(day.delirium_drug_evidence[0])
    return OrganScore(organ="cns", display_name=name, score=sc, status="measured", evidence=evidence)


def _score_renal_day(day: DayClinicalData, *, guideline: SofaGuideline) -> OrganScore:
    name = organ_display_name(guideline, "renal")
    highest_cr = max(day.creatinine, key=lambda s: s.normalized) if day.creatinine else None
    lowest_uo = min(day.urine_output, key=lambda s: s.normalized) if day.urine_output else None
    has_rrt = bool(day.rrt_evidence)

    sc = score_renal(
        creatinine_mg_dl=highest_cr.normalized if highest_cr is not None else None,
        urine_output_ml_day=lowest_uo.normalized if lowest_uo is not None else None,
        rrt=has_rrt,
        guideline=guideline,
    )
    if sc is None:
        return OrganScore(organ="renal", display_name=name, score=None, status="missing")

    evidence: list[SofaEvidence] = []
    if guideline == "sofa-2-2025" and has_rrt:
        evidence.append(day.rrt_evidence[0])
    if highest_cr is not None:
        cr_sc = score_renal(creatinine_mg_dl=highest_cr.normalized, guideline=guideline)
        if cr_sc == sc:
            evidence.append(highest_cr.evidence)
    if lowest_uo is not None:
        uo_sc = score_renal(
            creatinine_mg_dl=None, urine_output_ml_day=lowest_uo.normalized, guideline=guideline
        )
        if uo_sc == sc:
            evidence.append(lowest_uo.evidence)
    if not evidence and highest_cr is not None:
        evidence.append(highest_cr.evidence)
    return OrganScore(organ="renal", display_name=name, score=sc, status="measured", evidence=evidence)


def compute_sofa_report(
    tagged_resources: Iterable[tuple[dict[str, Any], EvidenceSource]],
    *,
    guideline: SofaGuideline = "sofa-1996-sepsis3",
    baseline_mode: BaselineMode = "first_day",
    source_mode: SofaDataSource = "bundle",
    allow_spo2_fallback: bool = False,
    assume_room_air_fio2: bool = False,
    fhir_server: SofaServerSource | None = None,
    patient_override: SofaPatient | None = None,
    extra_issues: list[SofaIssue] | None = None,
    computed_at: str | None = None,
) -> SofaReport:
    """Compute a complete daily `SofaReport` deterministically from tagged FHIR R4 resources."""
    extracted = extract_clinical_data(tagged_resources)
    issues: list[SofaIssue] = [*(extra_issues or []), *extracted.issues]
    patient = extracted.patient or patient_override

    raw_days: list[tuple[str, dict[OrganSystem, OrganScore]]] = []
    for date in sorted(extracted.days):
        day_data = extracted.days[date]
        organs: dict[OrganSystem, OrganScore] = {
            "respiration": _score_respiration_day(
                day_data,
                guideline=guideline,
                allow_spo2_fallback=allow_spo2_fallback,
                assume_room_air_fio2=assume_room_air_fio2,
                issues=issues,
            ),
            "coagulation": _score_coagulation_day(day_data, guideline=guideline),
            "liver": _score_liver_day(day_data, guideline=guideline),
            "cardiovascular": _score_cardiovascular_day(day_data, guideline=guideline, issues=issues),
            "cns": _score_cns_day(day_data, guideline=guideline),
            "renal": _score_renal_day(day_data, guideline=guideline),
        }
        raw_days.append((date, organs))

    baseline_score: int | None = None
    if raw_days:
        if baseline_mode == "zero":
            baseline_score = 0
        else:
            first_organs = raw_days[0][1]
            baseline_score = sum(o.score for o in first_organs.values() if o.score is not None)

    daily_scores: list[DailySofa] = []
    for date, organs in raw_days:
        total = sum(o.score for o in organs.values() if o.score is not None)
        missing = [k for k in ALL_ORGANS if organs[k].score is None]
        measured = len(ALL_ORGANS) - len(missing)
        delta = total - baseline_score if baseline_score is not None else None
        alert = delta is not None and delta >= 2
        daily_scores.append(
            DailySofa(
                date=date,
                total_score=total,
                min_possible_total=total,
                max_possible_total=total + 4 * len(missing),
                measured_domains=measured,
                missing_domains=missing,
                delta_from_baseline=delta,
                sepsis3_alert=alert,
                partial_data=measured < len(ALL_ORGANS),
                organs=organs,
            )
        )

    max_total = max((d.total_score for d in daily_scores), default=None)
    return SofaReport(
        guideline=guideline,
        baseline_mode=baseline_mode,
        baseline_score=baseline_score,
        source_mode=source_mode,
        allow_spo2_fallback=allow_spo2_fallback,
        assume_room_air_fio2=assume_room_air_fio2,
        computed_at=computed_at or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        patient=patient,
        fhir_server=fhir_server or SofaServerSource(status="disabled"),
        days=daily_scores,
        max_total_score=max_total,
        any_sepsis3_alert=any(d.sepsis3_alert for d in daily_scores),
        issues=issues,
    )


def compute_sofa_from_bundle(
    bundle: dict[str, Any],
    *,
    guideline: SofaGuideline = "sofa-1996-sepsis3",
    baseline_mode: BaselineMode = "first_day",
    allow_spo2_fallback: bool = False,
    assume_room_air_fio2: bool = False,
    computed_at: str | None = None,
) -> SofaReport:
    """Convenience entrypoint for computing a daily SOFA report from a local FHIR R4 Bundle."""
    tagged: list[tuple[dict[str, Any], EvidenceSource]] = [
        (res, "bundle") for res in bundle_resources(bundle)
    ]
    return compute_sofa_report(
        tagged,
        guideline=guideline,
        baseline_mode=baseline_mode,
        source_mode="bundle",
        allow_spo2_fallback=allow_spo2_fallback,
        assume_room_air_fio2=assume_room_air_fio2,
        fhir_server=SofaServerSource(status="disabled"),
        computed_at=computed_at,
    )
