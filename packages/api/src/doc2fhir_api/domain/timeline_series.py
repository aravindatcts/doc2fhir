"""Pure numeric trend-series aggregation, unit conversion, and reference-range flagging.

Strictly side-effect free: never mutates input `TimelineEvent` objects in place.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable

from doc2fhir_api.domain.timeline_models import (
    Flag,
    FlagBasis,
    ReferenceRange,
    SeriesPoint,
    TimelineEvent,
    TimelineIssue,
    TimelineSeries,
)

_RATE_SUFFIXES = ("/min", "/h", "/hr")

# Unit conversions used to keep one trend per test (UCUM code -> code). Exact, unit-only conversions; nothing
# that depends on the analyte (mg/dL <-> mmol/L) is converted.
_CONVERSIONS: dict[tuple[str, str], Callable[[float], float]] = {
    ("[degF]", "Cel"): lambda v: (v - 32) * 5 / 9,
    ("Cel", "[degF]"): lambda v: v * 9 / 5 + 32,
    ("[lb_av]", "kg"): lambda v: v * 0.45359237,
    ("kg", "[lb_av]"): lambda v: v / 0.45359237,
    ("g", "kg"): lambda v: v / 1000,
    ("kg", "g"): lambda v: v * 1000,
}


def _trend_events(dated: list[TimelineEvent]) -> dict[str, list[tuple[TimelineEvent, float]]]:
    groups: dict[str, list[tuple[TimelineEvent, float]]] = defaultdict(list)
    for e in dated:
        if not isinstance(e.value, float) or not e.code or not e.code.code:
            continue
        if e.resource_type == "MedicationAdministration":
            if not (e.unit and e.unit.lower().endswith(_RATE_SUFFIXES)):
                continue
        elif e.resource_type != "Observation":
            continue
        groups[f"{e.code.system or ''}|{e.code.code}"].append((e, e.value))
    return groups


def _unit_key(e: TimelineEvent) -> str | None:
    return e.unit_code or e.unit


def _series_range(key: str, evs: list[TimelineEvent], issues: list[TimelineIssue]) -> ReferenceRange | None:
    """The reference range printed for this test, if every printed range agrees."""
    ranges = {(r.low, r.high): r for e in evs if (r := e.reference_range) is not None}
    if len(ranges) > 1:
        issues.append(
            TimelineIssue(
                code="reference_ranges_differ",
                message=f"{key}: the reports print different reference ranges; none is drawn on the trend.",
            )
        )
        return None
    return next(iter(ranges.values()), None)


def _compute_flag(
    e: TimelineEvent, value: float, was_converted: bool, rng: ReferenceRange | None
) -> tuple[Flag | None, FlagBasis | None]:
    if e.flag is not None:
        return e.flag, e.flag_basis
    if rng is not None and not was_converted:
        if rng.high is not None and value > rng.high:
            return "high", "range"
        if rng.low is not None and value < rng.low:
            return "low", "range"
    return None, None


def build_series(
    dated: list[TimelineEvent],
    issues: list[TimelineIssue],
    *,
    sort_key: Callable[[str], str],
) -> tuple[list[TimelineSeries], dict[str, tuple[Flag, FlagBasis]]]:
    """Return `(series, computed_range_flags)` without mutating input events."""
    out: list[TimelineSeries] = []
    computed_flags: dict[str, tuple[Flag, FlagBasis]] = {}

    for key, evs in _trend_events(dated).items():
        by_unit: dict[str | None, list[tuple[TimelineEvent, float]]] = defaultdict(list)
        for e, raw_val in evs:
            by_unit[_unit_key(e)].append((e, raw_val))
        target = max(by_unit, key=lambda u: len(by_unit[u]))
        groups: dict[str | None, list[tuple[TimelineEvent, float, float, bool]]] = defaultdict(list)
        converted: list[str] = []
        for unit, unit_evs in by_unit.items():
            conv = _CONVERSIONS.get((unit, target)) if unit and target and unit != target else None
            if conv is not None:
                converted.append(unit_evs[0][0].unit or str(unit))
                groups[target].extend((e, round(conv(v), 2), v, True) for e, v in unit_evs)
            else:
                groups[unit].extend((e, v, v, False) for e, v in unit_evs)
        if converted:
            issues.append(
                TimelineIssue(
                    code="units_converted",
                    message=(
                        f"{key}: values in {', '.join(converted)} are converted to "
                        f"{by_unit[target][0][0].unit or target} for the trend; "
                        "values keep their written unit."
                    ),
                )
            )
        if len(groups) > 1:
            issues.append(
                TimelineIssue(
                    code="mixed_units_split",
                    message=(
                        f"{key} is reported in units that cannot be converted exactly "
                        f"({', '.join(str(u) for u in groups)}); one series per unit."
                    ),
                )
            )
        for unit, points in groups.items():
            points.sort(key=lambda t: (sort_key(t[0].time or ""), t[0].id))
            native = [e for e, _, _, was_converted in points if not was_converted]
            first = native[0] if native else points[0][0]
            rng = _series_range(key, native, issues)
            built_points: list[SeriesPoint] = []
            for e, value, orig_val, was_converted in points:
                flag, flag_basis = _compute_flag(e, value, was_converted, rng)
                if e.flag is None and flag is not None and flag_basis is not None:
                    computed_flags[e.id] = (flag, flag_basis)
                built_points.append(
                    SeriesPoint(
                        time=e.time or "",
                        time_precision=e.time_precision or "date",
                        value=value,
                        event_id=e.id,
                        flag=flag,
                        flag_basis=flag_basis,
                        original_value=orig_val if was_converted else None,
                        original_unit=e.unit if was_converted else None,
                    )
                )
            out.append(
                TimelineSeries(
                    key=key,
                    label=(
                        first.code.display
                        if first.code and first.code.display and first.resource_type == "Observation"
                        else first.label
                    ),
                    unit=first.unit if native else unit,
                    points=built_points,
                    reference_range=rng,
                    converted_from=converted if unit == target else [],
                )
            )
    return sorted(out, key=lambda s: (s.label, s.unit or "")), computed_flags
