"""Pure FHIR R4 resource extractor for deterministic SOFA scoring (zero I/O, zero httpx)."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from doc2fhir_fhir.citations import EXT_CITATION, EXT_STATED_TIME, ID_FINDING, ID_MRN

from doc2fhir_sofa.codes import (
    LOINC_BILIRUBIN_TOTAL,
    LOINC_BODY_WEIGHT,
    LOINC_CREATININE,
    LOINC_DIASTOLIC_BP,
    LOINC_FIO2,
    LOINC_GCS_TOTAL,
    LOINC_MAP,
    LOINC_PAO2,
    LOINC_PAO2_FIO2,
    LOINC_PLATELETS,
    LOINC_SPO2,
    LOINC_SYSTOLIC_BP,
    LOINC_URINE_OUTPUT_24H,
    RXNORM_DELIRIUM_DRUGS,
    RXNORM_DOBUTAMINE,
    RXNORM_DOPAMINE,
    RXNORM_EPINEPHRINE,
    RXNORM_NOREPINEPHRINE,
    RXNORM_OTHER_VASO,
    SNOMED_ECMO,
    SNOMED_MCS,
    SNOMED_RESPIRATORY_SUPPORT,
    SNOMED_RRT,
    to_bilirubin_mg_dl,
    to_creatinine_mg_dl,
    to_fio2_fraction,
    to_mmhg,
    to_platelets_10e3_ul,
    to_urine_ml_per_day,
    to_vasopressor_mcg_kg_min,
    to_weight_kg,
)
from doc2fhir_sofa.models import (
    EvidenceSource,
    OrganSystem,
    SofaCitation,
    SofaEvidence,
    SofaIssue,
    SofaPatient,
)

_DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")
_DATETIME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?)")

_EXCLUDED_OBS_STATUS = frozenset({"entered-in-error", "cancelled"})
_ACTIVE_MED_STATUS = frozenset({"completed", "in-progress"})
_ACTIVE_PROC_STATUS = frozenset({"completed", "in-progress"})


@dataclass(frozen=True)
class TimedSample:
    date: str
    timestamp: str
    value: float
    unit: str | None
    normalized: float
    normalized_unit: str
    evidence: SofaEvidence


@dataclass(frozen=True)
class VasoSample:
    date: str
    timestamp: str
    agent: str  # "norepinephrine" | "epinephrine" | "dopamine" | "dobutamine" | "other"
    rate_mcg_kg_min: float | None
    weight_normalized: bool
    evidence: SofaEvidence


@dataclass
class DayClinicalData:
    date: str
    pf_direct: list[TimedSample] = field(default_factory=list)
    pao2: list[TimedSample] = field(default_factory=list)
    fio2: list[TimedSample] = field(default_factory=list)
    spo2: list[TimedSample] = field(default_factory=list)
    platelets: list[TimedSample] = field(default_factory=list)
    bilirubin: list[TimedSample] = field(default_factory=list)
    maps: list[TimedSample] = field(default_factory=list)
    sbp: list[TimedSample] = field(default_factory=list)
    dbp: list[TimedSample] = field(default_factory=list)
    gcs: list[TimedSample] = field(default_factory=list)
    creatinine: list[TimedSample] = field(default_factory=list)
    urine_output: list[TimedSample] = field(default_factory=list)
    vasopressors: list[VasoSample] = field(default_factory=list)
    respiratory_support_evidence: list[SofaEvidence] = field(default_factory=list)
    ecmo_evidence: list[SofaEvidence] = field(default_factory=list)
    mcs_evidence: list[SofaEvidence] = field(default_factory=list)
    rrt_evidence: list[SofaEvidence] = field(default_factory=list)
    delirium_drug_evidence: list[SofaEvidence] = field(default_factory=list)


@dataclass
class ExtractedPatientData:
    patient: SofaPatient | None
    days: dict[str, DayClinicalData]
    issues: list[SofaIssue]


def bundle_resources(bundle: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        entry["resource"]
        for entry in bundle.get("entry", [])
        if isinstance(entry, dict) and isinstance(entry.get("resource"), dict)
    ]


def extract_patient(resources: Iterable[dict[str, Any]]) -> SofaPatient | None:
    for res in resources:
        if res.get("resourceType") != "Patient" or not res.get("id"):
            continue
        mrn = next(
            (i.get("value") for i in res.get("identifier", []) if i.get("system") == ID_MRN),
            None,
        )
        names = res.get("name") or [{}]
        name = (
            names[0].get("text") or " ".join([*names[0].get("given", []), names[0].get("family", "")]).strip()
        )
        return SofaPatient(
            id=str(res["id"]),
            mrn=str(mrn) if mrn else None,
            name=str(name) if name else None,
            birth_date=res.get("birthDate") if isinstance(res.get("birthDate"), str) else None,
        )
    return None


def _codes(concept: Any) -> set[str]:
    if not isinstance(concept, dict):
        return set()
    return {str(c["code"]) for c in (concept.get("coding") or []) if isinstance(c, dict) and c.get("code")}


def _concept_text(concept: Any) -> str:
    if not isinstance(concept, dict):
        return ""
    parts: list[str] = []
    if isinstance(concept.get("text"), str):
        parts.append(concept["text"])
    for c in concept.get("coding") or []:
        if isinstance(c, dict) and isinstance(c.get("display"), str):
            parts.append(c["display"])
    return " ".join(parts).lower()


def _finding_id(res: dict[str, Any]) -> str | None:
    for ident in res.get("identifier") or []:
        if isinstance(ident, dict) and ident.get("system") == ID_FINDING and ident.get("value"):
            return str(ident["value"])
    return None


def _citations(res: dict[str, Any]) -> list[SofaCitation]:
    out: list[SofaCitation] = []
    for ext in res.get("extension") or []:
        if not isinstance(ext, dict) or ext.get("url") != EXT_CITATION:
            continue
        doc_id: str | None = None
        page: int | None = None
        quote: str | None = None
        bboxes: list[list[float]] = []
        for sub in ext.get("extension") or []:
            if not isinstance(sub, dict):
                continue
            url = sub.get("url")
            if url == "document" and isinstance(sub.get("valueString"), str):
                doc_id = sub["valueString"]
            elif (
                url == "page"
                and isinstance(sub.get("valuePositiveInt"), int)
                and sub["valuePositiveInt"] >= 1
            ):
                page = sub["valuePositiveInt"]
            elif url == "quote" and isinstance(sub.get("valueString"), str):
                quote = sub["valueString"]
            elif url == "bbox" and isinstance(sub.get("valueString"), str):
                try:
                    bboxes.append([float(x) for x in sub["valueString"].split(",")])
                except ValueError:
                    continue
        out.append(SofaCitation(document_id=doc_id, page=page, quote=quote, bboxes=bboxes))
    return out


def _stated_time(res: dict[str, Any]) -> str | None:
    for ext in res.get("extension") or []:
        if isinstance(ext, dict) and ext.get("url") == EXT_STATED_TIME:
            val_str = ext.get("valueString")
            if isinstance(val_str, str):
                return val_str
    return None


def _resource_time(res: dict[str, Any]) -> tuple[str | None, str | None]:
    """Return `(calendar_date YYYY-MM-DD, full_timestamp_as_written)`."""
    rtype = res.get("resourceType")
    candidates: list[Any] = []
    if rtype == "Observation":
        candidates = [
            res.get("effectiveDateTime"),
            (res.get("effectivePeriod") or {}).get("start")
            if isinstance(res.get("effectivePeriod"), dict)
            else None,
            res.get("effectiveInstant"),
            res.get("issued"),
        ]
    elif rtype == "MedicationAdministration":
        candidates = [
            res.get("effectiveDateTime"),
            (res.get("effectivePeriod") or {}).get("start")
            if isinstance(res.get("effectivePeriod"), dict)
            else None,
        ]
    elif rtype == "Procedure":
        candidates = [
            res.get("performedDateTime"),
            (res.get("performedPeriod") or {}).get("start")
            if isinstance(res.get("performedPeriod"), dict)
            else None,
        ]

    for raw in candidates:
        if not isinstance(raw, str) or not raw:
            continue
        m = _DATE_RE.match(raw)
        if not m:
            continue
        date = m.group(1)
        stated = _stated_time(res)
        if len(raw) == 10 and stated and stated.startswith(date):
            return date, stated
        return date, raw
    return None, None


def wall_clock_minutes(ts: str) -> float | None:
    """Parse wall-clock datetime (without timezone conversion) to epoch minutes for <=60m pairing."""
    m = _DATETIME_RE.match(ts)
    if not m:
        return None
    raw = m.group(1)
    fmt = "%Y-%m-%dT%H:%M:%S" if len(raw) == 19 else "%Y-%m-%dT%H:%M"
    try:
        dt = datetime.strptime(raw, fmt)
    except ValueError:
        return None
    return dt.timestamp() / 60.0


def _obs_quantity(res: dict[str, Any]) -> tuple[float | None, str | None]:
    q = res.get("valueQuantity")
    if (
        isinstance(q, dict)
        and isinstance(q.get("value"), int | float)
        and not isinstance(q.get("value"), bool)
    ):
        unit = q.get("code") or q.get("unit")
        return float(q["value"]), str(unit) if isinstance(unit, str) else None
    if isinstance(res.get("valueInteger"), int) and not isinstance(res.get("valueInteger"), bool):
        return float(res["valueInteger"]), "{score}"
    return None, None


def _evidence(
    res: dict[str, Any],
    *,
    metric: str,
    value: float | str | None,
    unit: str | None,
    normalized_value: float | None,
    normalized_unit: str | None,
    timestamp: str | None,
    source: EvidenceSource,
    derived: bool = False,
) -> SofaEvidence:
    rtype = str(res.get("resourceType") or "Resource")
    rid = f"{rtype}/{res.get('id') or 'unknown'}"
    return SofaEvidence(
        resource_id=rid,
        resource_type=rtype,
        metric=metric,
        value=value,
        unit=unit,
        normalized_value=round(normalized_value, 4) if normalized_value is not None else None,
        normalized_unit=normalized_unit,
        timestamp=timestamp,
        source=source,
        finding_id=_finding_id(res),
        derived=derived,
        citations=_citations(res),
    )


def _extract_body_weight_kg(tagged: list[tuple[dict[str, Any], EvidenceSource]]) -> float | None:
    weights: list[tuple[str, float]] = []
    for res, _ in tagged:
        if res.get("resourceType") != "Observation":
            continue
        if str(res.get("status") or "").lower() in _EXCLUDED_OBS_STATUS:
            continue
        if not (_codes(res.get("code")) & LOINC_BODY_WEIGHT):
            continue
        val, unit = _obs_quantity(res)
        if val is None:
            continue
        kg = to_weight_kg(val, unit)
        if kg is not None:
            _, ts = _resource_time(res)
            weights.append((ts or "", kg))
    if not weights:
        return None
    weights.sort(key=lambda pair: pair[0])
    return weights[-1][1]


def _classify_vasopressor(med_codes: set[str], text: str) -> str | None:
    if (
        med_codes & RXNORM_NOREPINEPHRINE
        or "norepinephrine" in text
        or "noradrenaline" in text
        or "levophed" in text
    ):
        return "norepinephrine"
    if med_codes & RXNORM_EPINEPHRINE or re.search(r"\bepinephrine\b", text) or "adrenaline" in text:
        return "epinephrine"
    if med_codes & RXNORM_DOPAMINE or "dopamine" in text:
        return "dopamine"
    if med_codes & RXNORM_DOBUTAMINE or "dobutamine" in text:
        return "dobutamine"
    if med_codes & RXNORM_OTHER_VASO or any(
        w in text for w in ("vasopressin", "phenylephrine", "milrinone", "angiotensin")
    ):
        return "other"
    return None


def _is_respiratory_support(codes: set[str], text: str) -> bool:
    if codes & SNOMED_RESPIRATORY_SUPPORT:
        return True
    return any(
        kw in text
        for kw in (
            "mechanical ventilation",
            "endotracheal intubation",
            "intubation",
            "ventilator",
            "bipap",
            "cpap",
            "non-invasive ventilation",
            "noninvasive ventilation",
            "high-flow nasal",
            "hfnc",
        )
    )


def _is_rrt(codes: set[str], text: str) -> bool:
    if codes & SNOMED_RRT:
        return True
    return any(kw in text for kw in ("hemodialysis", "dialysis", "crrt", "cvvh", "renal replacement"))


@dataclass(frozen=True)
class _ObsContext:
    res: dict[str, Any]
    rid: str
    date: str
    ts: str
    val: float
    unit: str | None
    source: EvidenceSource


def _append_sample(
    target: list[TimedSample],
    ctx: _ObsContext,
    metric: str,
    norm_val: float | None,
    norm_unit: str,
    organ: OrganSystem,
    issues: list[SofaIssue],
) -> None:
    if norm_val is None:
        issues.append(
            SofaIssue(
                severity="warning",
                code="unconvertible_unit",
                message=(
                    f"Ignored {ctx.rid} ({metric}): unit {ctx.unit!r} cannot be converted to {norm_unit}."
                ),
                date=ctx.date,
                organ=organ,
                resource=ctx.rid,
            )
        )
        return
    ev = _evidence(
        ctx.res,
        metric=metric,
        value=ctx.val,
        unit=ctx.unit,
        normalized_value=norm_val,
        normalized_unit=norm_unit,
        timestamp=ctx.ts,
        source=ctx.source,
    )
    target.append(TimedSample(ctx.date, ctx.ts, ctx.val, ctx.unit, norm_val, norm_unit, ev))


def extract_clinical_data(
    tagged_resources: Iterable[tuple[dict[str, Any], EvidenceSource]],
) -> ExtractedPatientData:
    """Parse tagged FHIR R4 resources into per-day SOFA inputs with full provenance."""
    tagged = list(tagged_resources)
    patient = extract_patient(r for r, _ in tagged)
    weight_kg = _extract_body_weight_kg(tagged)
    days: dict[str, DayClinicalData] = {}
    issues: list[SofaIssue] = []

    def day_bucket(date: str) -> DayClinicalData:
        if date not in days:
            days[date] = DayClinicalData(date=date)
        return days[date]

    for res, source in tagged:
        rtype = res.get("resourceType")
        rid = f"{rtype}/{res.get('id') or 'unknown'}"

        if rtype == "Observation":
            status = str(res.get("status") or "").lower()
            codes = _codes(res.get("code"))
            relevant = bool(
                codes
                & (
                    LOINC_PAO2_FIO2
                    | LOINC_PAO2
                    | LOINC_FIO2
                    | LOINC_SPO2
                    | LOINC_PLATELETS
                    | LOINC_BILIRUBIN_TOTAL
                    | LOINC_MAP
                    | LOINC_SYSTOLIC_BP
                    | LOINC_DIASTOLIC_BP
                    | LOINC_GCS_TOTAL
                    | LOINC_CREATININE
                    | LOINC_URINE_OUTPUT_24H
                )
            )
            if not relevant:
                continue
            if status in _EXCLUDED_OBS_STATUS:
                issues.append(
                    SofaIssue(
                        severity="info",
                        code="excluded_observation_status",
                        message=f"Excluded {rid} with status '{status}' from SOFA calculation.",
                        resource=rid,
                    )
                )
                continue
            date, ts = _resource_time(res)
            if not date or not ts:
                issues.append(
                    SofaIssue(
                        severity="warning",
                        code="undated_sofa_resource",
                        message=f"Skipped {rid}: missing calendar date; SOFA does not guess dates.",
                        resource=rid,
                    )
                )
                continue
            val, unit = _obs_quantity(res)
            if val is None:
                continue
            bucket = day_bucket(date)
            ctx = _ObsContext(res=res, rid=rid, date=date, ts=ts, val=val, unit=unit, source=source)

            if codes & LOINC_PAO2_FIO2:
                norm = to_mmhg(val, unit) if unit else val
                _append_sample(bucket.pf_direct, ctx, "pao2_fio2", norm, "mm[Hg]", "respiration", issues)
            elif codes & LOINC_PAO2:
                _append_sample(bucket.pao2, ctx, "pao2", to_mmhg(val, unit), "mm[Hg]", "respiration", issues)
            elif codes & LOINC_FIO2:
                _append_sample(
                    bucket.fio2, ctx, "fio2", to_fio2_fraction(val, unit), "fraction", "respiration", issues
                )
            elif codes & LOINC_SPO2:
                if 0.0 < val <= 100.0:
                    _append_sample(bucket.spo2, ctx, "spo2", val, "%", "respiration", issues)
            elif codes & LOINC_PLATELETS:
                _append_sample(
                    bucket.platelets,
                    ctx,
                    "platelets",
                    to_platelets_10e3_ul(val, unit),
                    "10*3/uL",
                    "coagulation",
                    issues,
                )
            elif codes & LOINC_BILIRUBIN_TOTAL:
                _append_sample(
                    bucket.bilirubin,
                    ctx,
                    "bilirubin_total",
                    to_bilirubin_mg_dl(val, unit),
                    "mg/dL",
                    "liver",
                    issues,
                )
            elif codes & LOINC_MAP:
                _append_sample(
                    bucket.maps,
                    ctx,
                    "map",
                    to_mmhg(val, unit or "mm[Hg]"),
                    "mm[Hg]",
                    "cardiovascular",
                    issues,
                )
            elif codes & LOINC_SYSTOLIC_BP:
                _append_sample(
                    bucket.sbp,
                    ctx,
                    "sbp",
                    to_mmhg(val, unit or "mm[Hg]"),
                    "mm[Hg]",
                    "cardiovascular",
                    issues,
                )
            elif codes & LOINC_DIASTOLIC_BP:
                _append_sample(
                    bucket.dbp,
                    ctx,
                    "dbp",
                    to_mmhg(val, unit or "mm[Hg]"),
                    "mm[Hg]",
                    "cardiovascular",
                    issues,
                )
            elif codes & LOINC_GCS_TOTAL:
                if 3.0 <= val <= 15.0 and val == int(val):
                    _append_sample(bucket.gcs, ctx, "gcs_total", val, "{score}", "cns", issues)
                else:
                    issues.append(
                        SofaIssue(
                            severity="warning",
                            code="invalid_gcs_value",
                            message=f"Ignored {rid}: GCS {val} outside integer range 3-15.",
                            date=date,
                            organ="cns",
                            resource=rid,
                        )
                    )
            elif codes & LOINC_CREATININE:
                _append_sample(
                    bucket.creatinine,
                    ctx,
                    "creatinine",
                    to_creatinine_mg_dl(val, unit),
                    "mg/dL",
                    "renal",
                    issues,
                )
            elif codes & LOINC_URINE_OUTPUT_24H:
                _append_sample(
                    bucket.urine_output,
                    ctx,
                    "urine_output_24h",
                    to_urine_ml_per_day(val, unit),
                    "mL/d",
                    "renal",
                    issues,
                )

        elif rtype == "MedicationAdministration":
            med_concept = res.get("medicationCodeableConcept")
            med_codes = _codes(med_concept)
            med_text = _concept_text(med_concept)
            agent = _classify_vasopressor(med_codes, med_text)
            is_delirium = bool(med_codes & RXNORM_DELIRIUM_DRUGS)
            if agent is None and not is_delirium:
                continue

            status = str(res.get("status") or "").lower()
            if status not in _ACTIVE_MED_STATUS:
                issues.append(
                    SofaIssue(
                        severity="info",
                        code="excluded_medication_status",
                        message=f"Excluded {rid} with status '{status}' (only completed/in-progress count).",
                        resource=rid,
                    )
                )
                continue
            date, ts = _resource_time(res)
            if not date or not ts:
                issues.append(
                    SofaIssue(
                        severity="warning",
                        code="undated_sofa_resource",
                        message=f"Skipped {rid}: missing administration date.",
                        resource=rid,
                    )
                )
                continue
            bucket = day_bucket(date)
            if is_delirium:
                bucket.delirium_drug_evidence.append(
                    _evidence(
                        res,
                        metric="delirium_drug",
                        value=med_text or "delirium pharmacotherapy",
                        unit=None,
                        normalized_value=None,
                        normalized_unit=None,
                        timestamp=ts,
                        source=source,
                    )
                )
            if agent is not None:
                dosage_raw = res.get("dosage")
                dosage: dict[str, Any] = dosage_raw if isinstance(dosage_raw, dict) else {}
                dq = dosage.get("rateQuantity") or dosage.get("dose")
                raw_val: float | None = None
                raw_unit: str | None = None
                if isinstance(dq, dict) and isinstance(dq.get("value"), int | float):
                    raw_val = float(dq["value"])
                    u = dq.get("code") or dq.get("unit")
                    raw_unit = str(u) if isinstance(u, str) else None
                rate: float | None = None
                weight_norm = False
                if raw_val is not None:
                    rate, weight_norm = to_vasopressor_mcg_kg_min(raw_val, raw_unit, weight_kg=weight_kg)
                ev = _evidence(
                    res,
                    metric=f"vasopressor:{agent}",
                    value=raw_val,
                    unit=raw_unit,
                    normalized_value=rate,
                    normalized_unit="mcg/kg/min" if rate is not None else None,
                    timestamp=ts,
                    source=source,
                )
                bucket.vasopressors.append(VasoSample(date, ts, agent, rate, weight_norm, ev))

        elif rtype == "Procedure":
            status = str(res.get("status") or "").lower()
            if status not in _ACTIVE_PROC_STATUS:
                continue
            proc_codes = _codes(res.get("code"))
            proc_text = _concept_text(res.get("code"))
            is_resp = _is_respiratory_support(proc_codes, proc_text)
            is_ecmo = bool(proc_codes & SNOMED_ECMO) or "ecmo" in proc_text
            is_mcs = bool(proc_codes & SNOMED_MCS) or any(
                w in proc_text for w in ("iabp", "impella", "va-ecmo")
            )
            is_rrt = _is_rrt(proc_codes, proc_text)
            if not (is_resp or is_ecmo or is_mcs or is_rrt):
                continue
            date, ts = _resource_time(res)
            if not date or not ts:
                continue
            bucket = day_bucket(date)
            ev = _evidence(
                res,
                metric="procedure",
                value=proc_text or "procedure",
                unit=None,
                normalized_value=None,
                normalized_unit=None,
                timestamp=ts,
                source=source,
            )
            if is_resp or is_ecmo:
                bucket.respiratory_support_evidence.append(ev)
            if is_ecmo:
                bucket.ecmo_evidence.append(ev)
            if is_mcs:
                bucket.mcs_evidence.append(ev)
            if is_rrt:
                bucket.rrt_evidence.append(ev)

    return ExtractedPatientData(patient=patient, days=days, issues=issues)


def derive_maps_from_bp(day: DayClinicalData, issues: list[SofaIssue]) -> list[TimedSample]:
    """Derive MAP = (SBP + 2*DBP)/3 when SBP and DBP share the exact same timestamp."""
    sbp_by_ts: dict[str, list[TimedSample]] = defaultdict(list)
    for s in day.sbp:
        sbp_by_ts[s.timestamp].append(s)
    derived: list[TimedSample] = []
    for d in day.dbp:
        matches = sbp_by_ts.get(d.timestamp)
        if not matches:
            continue
        s = matches[0]
        map_val = round((s.normalized + 2.0 * d.normalized) / 3.0, 2)
        ev = SofaEvidence(
            resource_id=s.evidence.resource_id,
            resource_type="Observation",
            metric="map_derived_from_bp",
            value=f"{s.value:g}/{d.value:g}",
            unit="mm[Hg]",
            normalized_value=map_val,
            normalized_unit="mm[Hg]",
            timestamp=s.timestamp,
            source=s.evidence.source,
            finding_id=s.evidence.finding_id,
            derived=True,
            citations=s.evidence.citations,
        )
        derived.append(TimedSample(day.date, s.timestamp, map_val, "mm[Hg]", map_val, "mm[Hg]", ev))
    if derived and not day.maps:
        issues.append(
            SofaIssue(
                severity="info",
                code="map_derived_from_bp",
                message=(
                    "MAP derived from paired SBP/DBP as (SBP + 2*DBP)/3; no direct MAP recorded on this day."
                ),
                date=day.date,
                organ="cardiovascular",
            )
        )
    return derived
