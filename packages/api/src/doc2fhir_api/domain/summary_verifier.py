"""Pure clinical-course summary prompt builder & sentence-level grounding verifier (ADR 0008).

Zero HTTP or framework imports. Model adapters live in `doc2fhir_api.infrastructure.llm_adapter`.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from doc2fhir_extract import catalog
from pydantic import BaseModel, Field

from doc2fhir_api.domain.timeline_models import TimelineEvent, TimelineResponse

SummaryLLM = Callable[[str], str]
SummaryStatus = Literal["ok", "no_grounded_sentences", "model_error", "model_output_not_parsed", "no_events"]

MAX_EVENTS = 300
MAX_CITED = 12
NOTICE = (
    "Draft from cited timeline events. Checks cover dates, times, named concepts, and supported measurement "
    "values and trends. Check the cited events for the full context."
)


class SummarySentence(BaseModel):
    text: str
    event_ids: list[str]
    accepted: bool
    reasons: list[str] = Field(default_factory=list)


class ClinicalSummary(BaseModel):
    run_id: str
    status: SummaryStatus
    model: str | None = None
    generated_at: str
    sentences: list[SummarySentence] = Field(default_factory=list)
    accepted: int = 0
    rejected: int = 0
    events_in_prompt: int = 0
    error: str | None = None
    notice: str = NOTICE


PROMPT_HEAD = """You are writing the clinical course of a hospital stay for a clinician, from a list of
timeline events extracted from the patient's chart. Use ONLY these events.

Rules:
- Write 4 to 8 short sentences in time order: presentation, key results, treatments and procedures, moves
  between units, and the latest state shown by the events.
- Every sentence must list the ids of the events it is based on (1 to 12 ids).
- Copy numbers, units and times exactly as they appear in the events you cite. Do not calculate, round,
  convert or estimate anything (no durations, no totals, no averages).
- Name only tests, drugs, diagnoses and procedures that appear in the events you cite.
- Do not add diagnoses, causes, or recommendations that are not in the events.
- Reply with JSON only: {"sentences": [{"text": "...", "events": ["E1", "E7"]}]}

Events (id | time | kind | what | value | status/flag):
"""


@dataclass
class PromptEvents:
    lines: list[str]
    ids: dict[str, str]
    events: dict[str, TimelineEvent]


def _when(e: TimelineEvent) -> str:
    t = (e.time or "").replace("T", " ")
    if e.time_precision in ("local_datetime", "datetime"):
        t = t[:16]
    if e.end:
        t += f" to {e.end.replace('T', ' ')[:16]}"
    return t


def _fact(e: TimelineEvent) -> tuple[Any, ...]:
    return (e.label.lower(), e.value, e.unit, e.time)


def select_events(timeline: TimelineResponse, max_events: int = MAX_EVENTS) -> list[TimelineEvent]:
    seen: set[tuple[Any, ...]] = set()
    events: list[TimelineEvent] = []
    for day in timeline.days:
        for e in day.events:
            if _fact(e) in seen:
                continue
            seen.add(_fact(e))
            events.append(e)
    if len(events) <= max_events:
        return events
    keep: set[str] = {e.id for e in events if e.resource_type != "Observation"}
    by_code: dict[str, list[TimelineEvent]] = defaultdict(list)
    for e in events:
        if e.resource_type == "Observation":
            by_code[e.code.code if e.code and e.code.code else e.label].append(e)
    for evs in by_code.values():
        numeric: list[tuple[TimelineEvent, float]] = [(e, e.value) for e in evs if isinstance(e.value, float)]
        picks = [evs[0], evs[-1]]
        if numeric:
            picks.append(min(numeric, key=lambda pair: pair[1])[0])
            picks.append(max(numeric, key=lambda pair: pair[1])[0])
        keep.update(e.id for e in picks)
    return [e for e in events if e.id in keep][:max_events]


def _num(v: float | str) -> str:
    if isinstance(v, float):
        return f"{v:g}"
    return str(v)


def build_prompt(timeline: TimelineResponse, max_events: int = MAX_EVENTS) -> tuple[str, PromptEvents]:
    events = select_events(timeline, max_events)
    lines: list[str] = []
    ids: dict[str, str] = {}
    for i, e in enumerate(events, start=1):
        sid = f"E{i}"
        ids[sid] = e.id
        value = "" if e.value is None else f"{_num(e.value)} {e.unit or ''}".strip()
        flag = e.interpretation or (f"{e.flag} (outside printed range)" if e.flag else "")
        status = " ".join(x for x in (e.status or "", flag) if x)
        lines.append(f"{sid} | {_when(e)} | {e.category} | {e.label} | {value} | {status}".rstrip(" |"))
    return PROMPT_HEAD + "\n".join(lines) + "\n", PromptEvents(lines, ids, {e.id: e for e in events})


_TIME = re.compile(r"(?<![\d:])(\d{1,2}):(\d{2})(?![\d:])")
_ISO_DATE = re.compile(r"(?<![\d-])(\d{4})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])(?![\d-])")
_DATE = re.compile(r"(?<![\d/])(0?[1-9]|1[0-2])/(0?[1-9]|[12]\d|3[01])(?:/(\d{2,4}))?(?![\d/])")
_NUMBER = re.compile(r"(?<![\d.])\d+(?:\.\d+)?")
_TREND = re.compile(
    r"\b(?P<verb>rose|risen|increas\w*|went up|fell|fallen|decreas\w*|drop\w*|went down|declin\w*)\b",
    re.I,
)
_FROM_TO = re.compile(r"\bfrom\s+(?P<first>\d+(?:\.\d+)?)\s+to\s+(?P<last>\d+(?:\.\d+)?)\b", re.I)
_UNIT_CHOICES = "|".join(re.escape(unit) for unit in sorted(catalog.UNIT_TO_UCUM, key=len, reverse=True))
_NUMBER_WITH_UNIT = re.compile(
    rf"(?P<value>{_NUMBER.pattern})\s*(?P<unit>{_UNIT_CHOICES})(?![A-Za-z0-9/])",
    re.I,
)
_UNSUPPORTED_RELATION = re.compile(
    r"\b(because|due to|in response to|normal[izse]+d|improved|worsened|started\b[^.;]*?\bfor)\b", re.I
)


@dataclass(frozen=True)
class _Concept:
    key: str
    aliases: tuple[str, ...]
    codes: frozenset[str]


def _concepts() -> list[_Concept]:
    out = [
        _Concept(m.key, m.aliases, frozenset(c.code for c in m.codes_by_ucum.values()))
        for m in catalog.MEASUREMENTS
    ]
    out.append(
        _Concept(
            "blood_pressure",
            catalog.BP_ALIASES,
            frozenset({catalog.SYSTOLIC_BP.code, catalog.DIASTOLIC_BP.code}),
        )
    )
    for group in (catalog.DIAGNOSES, catalog.MEDICATIONS, catalog.PROCEDURES):
        out += [_Concept(c.key, c.aliases, frozenset(x.code for x in c.codings)) for c in group]
    return out


CONCEPTS = _concepts()


def _alias_regex(alias: str) -> re.Pattern[str]:
    words = r"\s+".join(re.escape(w).replace("'", "['’]") for w in alias.split())
    flags = 0 if len(alias) <= 3 else re.I
    pattern = words.upper() if len(alias) <= 3 else words
    return re.compile(rf"(?<![A-Za-z]){pattern}(?![A-Za-z])", flags)


_ALIAS_RX = [(c, alias, _alias_regex(alias)) for c in CONCEPTS for alias in c.aliases]


def concepts_named(text: str) -> list[tuple[_Concept, str]]:
    hits: list[tuple[int, int, _Concept, str]] = []
    for concept, _, rx in _ALIAS_RX:
        hits += [(m.start(), m.end(), concept, m.group(0)) for m in rx.finditer(text)]
    hits.sort(key=lambda h: (-(h[1] - h[0]), h[0]))
    taken: list[tuple[int, int, _Concept, str]] = []
    for s, e, concept, written in hits:
        if any(s < te and e > ts for ts, te, _, _ in taken):
            continue
        taken.append((s, e, concept, written))
    return [(concept, written) for _, _, concept, written in sorted(taken, key=lambda t: t[0])]


def _numbers_in(text: str) -> set[float]:
    return {float(n) for n in _NUMBER.findall(text)}


def _short_date_present(match: re.Match[str], dates: set[tuple[int, int, int]]) -> bool:
    month_day = (int(match[1]), int(match[2]))
    year = int(match[3]) if match[3] else None
    return any(
        (m, d) == month_day and (year is None or year == (y if len(match[3]) == 4 else y % 100))
        for y, m, d in dates
    )


def _evidence(events: Iterable[TimelineEvent]) -> tuple[set[float], set[str], set[tuple[int, int, int]], str]:
    numbers: set[float] = set()
    times: set[str] = set()
    dates: set[tuple[int, int, int]] = set()
    texts: list[str] = []
    for e in events:
        if isinstance(e.value, float):
            numbers.add(e.value)
        parts = [
            e.label,
            str(e.value or ""),
            e.unit or "",
            e.code.display if e.code and e.code.display else "",
        ]
        parts += [c.quote or "" for c in e.citations]
        if e.reference_range and e.reference_range.text:
            parts.append(e.reference_range.text)
        for p in parts:
            numbers |= _numbers_in(p)
        for t in (e.time, e.end):
            if not t:
                continue
            if len(t) >= 10:
                y, m, d = int(t[:4]), int(t[5:7]), int(t[8:10])
                numbers |= {float(y), float(m), float(d)}
                dates.add((y, m, d))
            if len(t) >= 16 and t[10] == "T":
                hh, mm = t[11:13], t[14:16]
                times.add(f"{int(hh)}:{mm}")
                numbers |= {float(hh), float(mm)}
        texts.append(" ".join(parts))
    return numbers, times, dates, " ".join(texts)


def _measurement_relationships(text: str, cited: list[TimelineEvent]) -> list[str]:
    concepts = {c for c, _ in concepts_named(text)}
    measurements = [
        event
        for event in cited
        if event.category in {"lab", "vital"}
        and isinstance(event.value, float)
        and event.code is not None
        and any(event.code.code in concept.codes for concept in concepts)
    ]
    trend = _TREND.search(text)
    change = _FROM_TO.search(text)
    if (trend or change) and measurements:
        if change is None:
            return ["unsupported_trend"]
        first, last = float(change["first"]), float(change["last"])
        if trend:
            increasing = trend["verb"].lower().startswith(("ros", "ris", "increas", "went up"))
            if first == last or (last > first) != increasing:
                return ["trend_direction_mismatch"]
        if not any(
            a.time
            and b.time
            and a.time < b.time
            and a.value == first
            and b.value == last
            and a.code == b.code
            and (a.unit_code or a.unit) == (b.unit_code or b.unit)
            for a in measurements
            for b in measurements
        ):
            return ["trend_not_in_cited_events"]
    if not measurements:
        return []

    for clause in re.split(r"\band\b|;", text, flags=re.I):
        clause_concepts = {c for c, _ in concepts_named(clause)} or concepts
        clocks = {f"{int(m[1])}:{m[2]}" for m in _TIME.finditer(clause)}
        iso_dates = {tuple(map(int, m.groups())) for m in _ISO_DATE.finditer(clause)}
        short_dates = list(_DATE.finditer(clause))
        remaining = _DATE.sub(" ", _ISO_DATE.sub(" ", _TIME.sub(" ", clause)))
        units = {
            (float(m["value"]), catalog.to_ucum(m["unit"])) for m in _NUMBER_WITH_UNIT.finditer(remaining)
        }
        values = _numbers_in(_NUMBER_WITH_UNIT.sub(r"\g<value> ", remaining))
        matching = set()
        measurements_with_units = set()
        for event in measurements:
            if event.code is None or not any(event.code.code in concept.codes for concept in clause_concepts):
                continue
            _, times, dates, _ = _evidence([event])
            if (
                clocks <= times
                and iso_dates <= dates
                and all(_short_date_present(m, dates) for m in short_dates)
            ):
                matching.add(event.value)
                measurements_with_units.add((event.value, event.unit_code or catalog.to_ucum(event.unit)))
        if not values <= matching or not units <= measurements_with_units:
            return ["measurement_not_in_cited_event"]
    return []


def check_sentence(text: str, cited: list[TimelineEvent]) -> list[str]:
    if not text.strip():
        return ["empty_sentence"]
    if not cited:
        return ["no_cited_events"]
    numbers, times, dates, evidence_text = _evidence(cited)
    reasons: list[str] = []
    rest = text
    for m in _TIME.finditer(text):
        if f"{int(m[1])}:{m[2]}" not in times:
            reasons.append(f"time_not_in_cited_events:{m[0]}")
    rest = _TIME.sub(" ", rest)
    for m in _ISO_DATE.finditer(rest):
        if (int(m[1]), int(m[2]), int(m[3])) not in dates:
            reasons.append(f"date_not_in_cited_events:{m[0]}")
    rest = _ISO_DATE.sub(" ", rest)
    for m in _DATE.finditer(rest):
        if not _short_date_present(m, dates):
            reasons.append(f"date_not_in_cited_events:{m[0]}")
    rest = _DATE.sub(" ", rest)
    for n in _NUMBER.findall(_NUMBER_WITH_UNIT.sub(r"\g<value> ", rest)):
        if float(n) not in numbers:
            reasons.append(f"number_not_in_cited_events:{n}")
    cited_codes = {e.code.code for e in cited if e.code and e.code.code}
    for concept, written in concepts_named(text):
        if concept.codes & cited_codes:
            continue
        if any(_alias_regex(a).search(evidence_text) for a in concept.aliases):
            continue
        reasons.append(f"concept_not_in_cited_events:{written}")
    if reasons:
        return reasons
    if _UNSUPPORTED_RELATION.search(text):
        return ["unsupported_relationship"]
    return _measurement_relationships(text, cited)


def _load_json(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return None


def _parse(raw: str) -> list[dict[str, Any]] | None:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    data = _load_json(text)
    if data is None:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            data = _load_json(text[start : end + 1])
    items = data.get("sentences") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return None
    return [x for x in items if isinstance(x, dict)]


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _extract_short_ids(item: dict[str, Any]) -> list[str]:
    raw = item.get("events") if "events" in item else item.get("event_ids")
    if isinstance(raw, list):
        return [str(x) for x in raw]
    if isinstance(raw, str) and raw.strip():
        return [raw.strip()]
    return []


def summarize(
    timeline: TimelineResponse, llm: SummaryLLM, *, model: str | None = None, max_events: int = MAX_EVENTS
) -> ClinicalSummary:
    prompt, pe = build_prompt(timeline, max_events)

    def result(status: SummaryStatus, **kw: Any) -> ClinicalSummary:
        return ClinicalSummary(
            run_id=timeline.run_id,
            model=model,
            generated_at=_now(),
            events_in_prompt=len(pe.ids),
            status=status,
            **kw,
        )

    if not pe.ids:
        return result("no_events")
    try:
        raw = llm(prompt)
    except Exception as exc:  # noqa: BLE001 - reported to the caller, never raised to the UI
        return result("model_error", error=f"{type(exc).__name__}: {str(exc)[:300]}")
    items = _parse(raw)
    if items is None:
        return result("model_output_not_parsed", error=raw[:300] or "the model returned an empty answer")

    sentences: list[SummarySentence] = []
    for item in items:
        text = str(item.get("text") or "").strip()
        short = _extract_short_ids(item)
        unknown = [s for s in short if s not in pe.ids]
        event_ids = list(dict.fromkeys(pe.ids[s] for s in short if s in pe.ids))
        reasons = [f"unknown_event:{s}" for s in unknown]
        if len(event_ids) > MAX_CITED:
            reasons.append("too_many_cited_events")
        reasons += check_sentence(text, [pe.events[i] for i in event_ids])
        sentences.append(
            SummarySentence(text=text, event_ids=event_ids, accepted=not reasons, reasons=reasons)
        )
    accepted = sum(s.accepted for s in sentences)
    return result(
        "ok" if accepted else "no_grounded_sentences",
        sentences=sentences,
        accepted=accepted,
        rejected=len(sentences) - accepted,
    )
