"""Patient timeline for one viewer run: the run's FHIR bundle, combined with what the FHIR server holds.

Pure functions only (no I/O): `build_timeline(run_id, bundle, server)` turns FHIR resources into dated events
grouped by day, numeric series for trend charts, and an `undated` list.

Time rules (decision 0003, flag never guess):
- Times are taken as written. A stated time without a time zone (the mapper keeps the date in the FHIR
  element and the full time in the stated-effective-time extension) is shown as `local_datetime`. Times with
  a zone are `datetime`. Mixed time zones are NOT converted: events sort and group by the wall-clock time
  as written.
- Date-only events keep precision `date` and sort at the start of their day; a year or month stays a year or
  month group of its own. Nothing is placed on a guessed day.
- A resource without any time goes to `undated` with a reason.
- When the run and the server hold the same resource (same `Type/id`) the run's copy is shown; if the copies
  differ in code, value or time an issue says so.
- A server resource that cites this run's own document but is not in the run's bundle comes from an earlier
  extraction of the same PDF (older pipeline, different findings). It is listed under `superseded`, not placed
  on the timeline or in a series: the run is the current reading of that document.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Literal

from doc2fhir_fhir.citations import (
    EXT_CITATION,
    EXT_STATED_TIME,
    ID_DOCUMENT,
    ID_FINDING,
    ID_MRN,
    TAG_EFFECTIVE_TIME_SOURCE,
)
from pydantic import BaseModel, Field

TimePrecision = Literal["year", "month", "date", "local_datetime", "datetime"]
Category = Literal[
    "lab",
    "vital",
    "observation",
    "condition",
    "encounter",
    "procedure",
    "medication",
    "report",
    "immunization",
    "allergy",
    "other",
]
ServerStatus = Literal["ok", "disabled", "not_queried", "patient_not_on_server", "unavailable"]
Source = Literal["run", "fhir_server"]

# Not events: the patient goes in the header; the document and provenance are bookkeeping.
NOT_EVENTS = {"Patient", "DocumentReference", "Provenance", "Bundle", "OperationOutcome"}

# Clinical types read from the FHIR server for the patient.
SERVER_TYPES = (
    "Observation",
    "Condition",
    "Encounter",
    "Procedure",
    "MedicationRequest",
    "MedicationAdministration",
    "MedicationStatement",
    "DiagnosticReport",
    "Immunization",
    "AllergyIntolerance",
)

# Where each type keeps its time, in order of preference: (element path, end-of-period path or None).
_TIME_FIELDS: dict[str, list[tuple[str, str | None]]] = {
    "Observation": [
        ("effectiveDateTime", None),
        ("effectivePeriod.start", "effectivePeriod.end"),
        ("effectiveInstant", None),
        ("issued", None),
    ],
    "Condition": [
        ("onsetDateTime", None),
        ("onsetPeriod.start", "onsetPeriod.end"),
        ("recordedDate", None),
    ],
    "Encounter": [("period.start", "period.end")],
    "Procedure": [("performedDateTime", None), ("performedPeriod.start", "performedPeriod.end")],
    "MedicationRequest": [("authoredOn", None)],
    "MedicationAdministration": [
        ("effectiveDateTime", None),
        ("effectivePeriod.start", "effectivePeriod.end"),
    ],
    "MedicationStatement": [
        ("effectiveDateTime", None),
        ("effectivePeriod.start", "effectivePeriod.end"),
        ("dateAsserted", None),
    ],
    "DiagnosticReport": [
        ("effectiveDateTime", None),
        ("effectivePeriod.start", "effectivePeriod.end"),
        ("issued", None),
    ],
    "Immunization": [("occurrenceDateTime", None), ("recorded", None)],
    "AllergyIntolerance": [
        ("onsetDateTime", None),
        ("onsetPeriod.start", "onsetPeriod.end"),
        ("recordedDate", None),
    ],
}

_CATEGORY_BY_TYPE: dict[str, Category] = {
    "Condition": "condition",
    "Encounter": "encounter",
    "Procedure": "procedure",
    "MedicationRequest": "medication",
    "MedicationAdministration": "medication",
    "MedicationStatement": "medication",
    "DiagnosticReport": "report",
    "Immunization": "immunization",
    "AllergyIntolerance": "allergy",
}

_TZ = re.compile(r"(Z|[+-]\d{2}:\d{2})$")
_YEAR = re.compile(r"^\d{4}$")
_MONTH = re.compile(r"^\d{4}-\d{2}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")


# --------------------------------------------------------------------------- response models


class CodeRef(BaseModel):
    system: str | None = None
    code: str | None = None
    display: str | None = None


class TimelineCitation(BaseModel):
    document_id: str | None = None
    page: int | None = None
    char_start: int | None = None
    char_end: int | None = None
    quote: str | None = None
    channel: str | None = None
    grounding_status: str | None = None
    bboxes: list[list[float]] = Field(default_factory=list)


class TimelineEvent(BaseModel):
    id: str  # "Observation/d2f-…"
    resource_type: str
    category: Category
    label: str
    code: CodeRef | None = None
    value: float | str | None = None
    unit: str | None = None
    status: str | None = None
    time: str | None = None
    end: str | None = None
    time_precision: TimePrecision | None = None
    time_field: str | None = None  # the FHIR element the time came from, or "stated-effective-time"
    time_source: str | None = None  # doc2fhir effective-time-source tag (how the time was derived)
    sources: list[Source]
    finding_id: str | None = None
    citations: list[TimelineCitation] = Field(default_factory=list)
    cited: bool = False


class UndatedEvent(TimelineEvent):
    reason: str


class SupersededEvent(TimelineEvent):
    reason: str


class TimelineDay(BaseModel):
    date: str  # as written: YYYY-MM-DD, or YYYY-MM / YYYY when the source gives no finer date
    precision: Literal["year", "month", "date"]
    events: list[TimelineEvent]


class SeriesPoint(BaseModel):
    time: str
    time_precision: TimePrecision
    value: float
    event_id: str


class TimelineSeries(BaseModel):
    key: str  # "system|code"
    label: str
    unit: str | None
    points: list[SeriesPoint]


class SpanMark(BaseModel):
    time: str
    time_precision: TimePrecision
    event_id: str


class TimelineSpan(BaseModel):
    """A stretch of time on a lane.

    `basis="mentions"`: from the first to the last dated mention (conditions) or administration (medications).
    It says when the source documents it, not when it was active. `basis="stated_period"`: a period the source
    states (a location stay); `end` is set only when the source states it (`end_stated`)."""

    key: str
    kind: Literal["condition", "medication", "location"]
    label: str
    code: CodeRef | None = None
    status: str | None = None
    start: str
    start_precision: TimePrecision
    end: str | None = None
    end_precision: TimePrecision | None = None
    end_stated: bool = False
    basis: Literal["mentions", "stated_period"]
    count: int  # mentions, including undated ones
    marks: list[SpanMark]
    pages: list[int]


class TimelineIssue(BaseModel):
    code: str
    message: str
    resource: str | None = None


class TimelinePatient(BaseModel):
    id: str
    mrn: str | None = None
    name: str | None = None
    birth_date: str | None = None


class RunSource(BaseModel):
    resources: int


class ServerSource(BaseModel):
    status: ServerStatus
    base_url: str | None = None
    resources: int = 0
    truncated: bool = False
    error: str | None = None


class TimelineSources(BaseModel):
    run: RunSource
    fhir_server: ServerSource


class TimelineRange(BaseModel):
    start: str | None = None
    end: str | None = None


class TimelineResponse(BaseModel):
    run_id: str
    patient: TimelinePatient | None
    sources: TimelineSources
    range: TimelineRange
    days: list[TimelineDay]
    series: list[TimelineSeries]
    undated: list[UndatedEvent]
    superseded: list[SupersededEvent]
    spans: list[TimelineSpan]
    issues: list[TimelineIssue]


# --------------------------------------------------------------------------- server snapshot


@dataclass
class ServerSnapshot:
    """What the FHIR server returned for the patient (built by `fhir_source.fetch_patient_resources`)."""

    status: ServerStatus
    base_url: str | None = None
    resources: list[dict[str, Any]] = field(default_factory=list)
    truncated: bool = False
    error: str | None = None
    issues: list[TimelineIssue] = field(default_factory=list)


# --------------------------------------------------------------------------- parsing helpers


def _get(res: dict[str, Any], path: str) -> Any:
    cur: Any = res
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def _stated_at(res: dict[str, Any], path: str) -> str | None:
    """The stated-time extension for the element at `path`: on the primitive itself (period._start),
    else on the resource (effective[x])."""
    parent, _, leaf = path.rpartition(".")
    holder = _get(res, parent) if parent else res
    exts = []
    if isinstance(holder, dict) and isinstance(holder.get(f"_{leaf}"), dict):
        exts = holder[f"_{leaf}"].get("extension", [])
    if not exts:
        exts = res.get("extension", [])
    return next(
        (
            e["valueString"]
            for e in exts
            if e.get("url") == EXT_STATED_TIME and isinstance(e.get("valueString"), str)
        ),
        None,
    )


def time_precision(value: str) -> TimePrecision | None:
    if _YEAR.match(value):
        return "year"
    if _MONTH.match(value):
        return "month"
    if _DATE.match(value):
        return "date"
    if _DATETIME.match(value):
        return "datetime" if _TZ.search(value) else "local_datetime"
    return None


def wall_clock(value: str) -> str:
    """Sort key: the time as written, without zone or fractional seconds. A date sorts before its times."""
    return _TZ.sub("", value)[:19]


def bundle_resources(bundle: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        e["resource"]
        for e in bundle.get("entry", [])
        if isinstance(e, dict) and isinstance(e.get("resource"), dict)
    ]


def find_patient(resources: list[dict[str, Any]]) -> TimelinePatient | None:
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
        return TimelinePatient(id=res["id"], mrn=mrn, name=name or None, birth_date=res.get("birthDate"))
    return None


def _citations(res: dict[str, Any]) -> list[TimelineCitation]:
    out: list[TimelineCitation] = []
    for ext in res.get("extension", []):
        if ext.get("url") != EXT_CITATION:
            continue
        c: dict[str, Any] = {"bboxes": []}
        for sub in ext.get("extension", []):
            url = sub.get("url")
            val = next((v for k, v in sub.items() if k.startswith("value")), None)
            if url == "bbox" and isinstance(val, str):
                try:
                    c["bboxes"].append([float(x) for x in val.split(",")])
                except ValueError:
                    continue
            elif url in ("document", "quote", "channel", "groundingStatus"):
                key = {"document": "document_id", "groundingStatus": "grounding_status"}.get(url, url)
                c[key] = val
            elif url in ("page", "charStart", "charEnd"):
                key = {"charStart": "char_start", "charEnd": "char_end"}.get(url, url)
                c[key] = val
        out.append(TimelineCitation(**c))
    return out


def _first_coding(concept: Any) -> CodeRef | None:
    if not isinstance(concept, dict):
        return None
    coding = (concept.get("coding") or [{}])[0]
    if not coding and not concept.get("text"):
        return None
    return CodeRef(system=coding.get("system"), code=coding.get("code"), display=coding.get("display"))


def _concept(res: dict[str, Any]) -> dict[str, Any] | None:
    rtype = res.get("resourceType")
    if rtype in ("MedicationRequest", "MedicationAdministration", "MedicationStatement"):
        c = res.get("medicationCodeableConcept")
    elif rtype == "Immunization":
        c = res.get("vaccineCode")
    elif rtype == "Encounter":
        c = (res.get("type") or [None])[0]
    else:
        c = res.get("code")
    return c if isinstance(c, dict) else None


def _label(res: dict[str, Any], concept: dict[str, Any] | None) -> str:
    if concept:
        if concept.get("text"):
            return str(concept["text"])
        for coding in concept.get("coding", []):
            if coding.get("display") or coding.get("code"):
                return str(coding.get("display") or coding.get("code"))
    if res.get("resourceType") == "Encounter":
        cls = res.get("class") or {}
        if cls.get("display") or cls.get("code"):
            return f"Encounter ({cls.get('display') or cls.get('code')})"
    return str(res.get("resourceType", "Resource"))


def _category(res: dict[str, Any]) -> Category:
    rtype = str(res.get("resourceType"))
    if rtype == "Observation":
        codes = {
            coding.get("code") for cat in res.get("category", []) for coding in (cat.get("coding") or [])
        }
        if "laboratory" in codes:
            return "lab"
        if "vital-signs" in codes:
            return "vital"
        return "observation"
    return _CATEGORY_BY_TYPE.get(rtype, "other")


def _value(res: dict[str, Any]) -> tuple[float | str | None, str | None]:
    if res.get("resourceType") == "MedicationAdministration":
        dosage = res.get("dosage") or {}
        dq = dosage.get("rateQuantity") or dosage.get("dose")
        if isinstance(dq, dict) and dq.get("value") is not None:
            return float(dq["value"]), dq.get("unit") or dq.get("code")
        return dosage.get("text"), None
    q = res.get("valueQuantity")
    if isinstance(q, dict) and q.get("value") is not None:
        return float(q["value"]), q.get("unit") or q.get("code")
    if res.get("valueString") is not None:
        return str(res["valueString"]), None
    cc = res.get("valueCodeableConcept")
    if isinstance(cc, dict):
        coding = (cc.get("coding") or [{}])[0]
        return cc.get("text") or coding.get("display") or coding.get("code"), None
    return None, None


def _status(res: dict[str, Any]) -> str | None:
    if res.get("resourceType") in ("Condition", "AllergyIntolerance"):
        parts = []
        for key in ("verificationStatus", "clinicalStatus"):
            coding = ((res.get(key) or {}).get("coding") or [{}])[0]
            if coding.get("code"):
                parts.append(str(coding["code"]))
        return "/".join(parts) or None
    status = res.get("status")
    return str(status) if status else None


def _tag(res: dict[str, Any], system: str) -> str | None:
    return next(
        (t.get("code") for t in (res.get("meta") or {}).get("tag", []) if t.get("system") == system),
        None,
    )


def _time(
    res: dict[str, Any], issues: list[TimelineIssue], key: str
) -> tuple[str | None, str | None, TimePrecision | None, str | None]:
    """(time, end, precision, field). Uses the stated-time extension when the element holds only its date."""
    for path, end_path in _TIME_FIELDS.get(str(res.get("resourceType")), []):
        value = _get(res, path)
        if not isinstance(value, str) or not value:
            continue
        precision = time_precision(value)
        if precision is None:
            issues.append(
                TimelineIssue(
                    code="unreadable_time",
                    message=f"{path} '{value}' is not a FHIR date/dateTime; the event is not placed by it.",
                    resource=key,
                )
            )
            continue
        end = _get(res, end_path) if end_path else None
        if isinstance(end, str) and end_path and time_precision(end) == "date":
            stated_end = _stated_at(res, end_path)
            if stated_end and stated_end.startswith(end) and time_precision(stated_end) == "local_datetime":
                end = stated_end
        stated = _stated_at(res, path)
        if stated and precision == "date":
            if stated.startswith(value) and time_precision(stated) == "local_datetime":
                return stated, end, "local_datetime", "stated-effective-time"
            issues.append(
                TimelineIssue(
                    code="stated_time_mismatch",
                    message=f"Stated time '{stated}' does not match {path} '{value}'; {path} is used.",
                    resource=key,
                )
            )
        return value, end if isinstance(end, str) else None, precision, path
    return None, None, None, None


def event_from_resource(res: dict[str, Any], source: Source, issues: list[TimelineIssue]) -> TimelineEvent:
    rtype = str(res.get("resourceType"))
    key = f"{rtype}/{res.get('id')}"
    concept = _concept(res)
    value, unit = _value(res)
    when, end, precision, time_field = _time(res, issues, key)
    citations = _citations(res)
    return TimelineEvent(
        id=key,
        resource_type=rtype,
        category=_category(res),
        label=_label(res, concept),
        code=_first_coding(concept),
        value=value,
        unit=unit,
        status=_status(res),
        time=when,
        end=end,
        time_precision=precision,
        time_field=time_field,
        time_source=_tag(res, TAG_EFFECTIVE_TIME_SOURCE),
        sources=[source],
        finding_id=next(
            (i.get("value") for i in res.get("identifier", []) if i.get("system") == ID_FINDING),
            None,
        ),
        citations=citations,
        cited=bool(citations),
    )


LOCATION_MARK = "#location-"


def location_events(res: dict[str, Any], source: Source, issues: list[TimelineIssue]) -> list[TimelineEvent]:
    """One event per Encounter.location stay, at its stated start; an end only where the source states one."""
    if res.get("resourceType") != "Encounter":
        return []
    key = f"Encounter/{res.get('id')}"
    out: list[TimelineEvent] = []
    for i, loc in enumerate(res.get("location") or []):
        if not isinstance(loc, dict):
            continue
        place = loc.get("location") or {}
        display = place.get("display") or place.get("reference") or "Unnamed location"
        stay = {"resourceType": "Encounter", "period": loc.get("period") or {}}
        when, end, precision, time_field = _time(stay, issues, f"{key}{LOCATION_MARK}{i}")
        citations = _citations(loc)
        out.append(
            TimelineEvent(
                id=f"{key}{LOCATION_MARK}{i}",
                resource_type="Encounter",
                category="encounter",
                label=f"Location: {display}",
                status=loc.get("status"),
                time=when,
                end=end,
                time_precision=precision,
                time_field=f"location[{i}].{time_field}" if time_field else None,
                time_source=_tag(res, TAG_EFFECTIVE_TIME_SOURCE),
                sources=[source],
                citations=citations,
                cited=bool(citations),
            )
        )
    return out


def _fingerprint(e: TimelineEvent) -> tuple[Any, ...]:
    code = (e.code.system, e.code.code) if e.code else None
    return code, e.value, e.unit, e.time


# --------------------------------------------------------------------------- building


def build_timeline(run_id: str, bundle: dict[str, Any], server: ServerSnapshot) -> TimelineResponse:
    run_resources = bundle_resources(bundle)
    issues: list[TimelineIssue] = []
    patient = find_patient(run_resources)
    if patient is None:
        issues.append(
            TimelineIssue(
                code="no_patient",
                message="The run's bundle has no Patient; nothing can be placed on a patient timeline.",
            )
        )
    issues.extend(server.issues)

    run_documents = {
        str(i.get("value"))
        for res in run_resources
        if res.get("resourceType") == "DocumentReference"
        for i in res.get("identifier", [])
        if i.get("system") == ID_DOCUMENT and i.get("value")
    }
    events: dict[str, TimelineEvent] = {}
    superseded: list[SupersededEvent] = []
    for res in run_resources:
        if res.get("resourceType") in NOT_EVENTS or not res.get("id"):
            continue
        ev = event_from_resource(res, "run", issues)
        events[ev.id] = ev
        events.update((loc.id, loc) for loc in location_events(res, "run", issues))
        run_documents.update(c.document_id for c in ev.citations if c.document_id)

    for res in server.resources:
        if res.get("resourceType") in NOT_EVENTS or not res.get("id"):
            continue
        key = f"{res['resourceType']}/{res['id']}"
        server_issues: list[TimelineIssue] = []
        ev = event_from_resource(res, "fhir_server", server_issues)
        if key in events:
            mine = events[key]
            mine.sources.append("fhir_server")
            for loc in location_events(res, "fhir_server", []):
                if loc.id in events:
                    events[loc.id].sources.append("fhir_server")
            if _fingerprint(mine) != _fingerprint(ev):
                issues.append(
                    TimelineIssue(
                        code="server_copy_differs",
                        message=(
                            f"The FHIR server's copy differs from the run's: run {_fingerprint(mine)}, "
                            f"server {_fingerprint(ev)}. The run's copy is shown."
                        ),
                        resource=key,
                    )
                )
            continue
        if any(c.document_id in run_documents for c in ev.citations):
            superseded.append(SupersededEvent(**ev.model_dump(), reason="same_document_not_in_this_run"))
            continue
        issues.extend(server_issues)
        events[key] = ev
        events.update((loc.id, loc) for loc in location_events(res, "fhir_server", issues))
    if superseded:
        issues.append(
            TimelineIssue(
                code="superseded_server_resources",
                message=(
                    f"{len(superseded)} resources on the FHIR server cite this run's document but are not in "
                    "this run (an earlier extraction of the same PDF); they are listed under `superseded`, "
                    "not placed on the timeline."
                ),
            )
        )

    dated = sorted(
        (e for e in events.values() if e.time),
        key=lambda e: (wall_clock(e.time or ""), e.category, e.label, e.id),
    )
    undated = [
        UndatedEvent(
            **e.model_dump(),
            reason=(
                "no_time_in_source"
                if e.resource_type in _TIME_FIELDS
                else f"unsupported_resource_type:{e.resource_type}"
            ),
        )
        for e in sorted(events.values(), key=lambda e: (e.category, e.label, e.id))
        if not e.time
    ]

    days: list[TimelineDay] = []
    for e in dated:
        assert e.time is not None and e.time_precision is not None
        day, day_precision = _day(e.time, e.time_precision)
        if days and days[-1].date == day:
            days[-1].events.append(e)
        else:
            days.append(TimelineDay(date=day, precision=day_precision, events=[e]))

    ends = [wall_clock(e.end or e.time or "") for e in dated]
    return TimelineResponse(
        run_id=run_id,
        patient=patient,
        sources=TimelineSources(
            run=RunSource(resources=len(run_resources)),
            fhir_server=ServerSource(
                status=server.status,
                base_url=server.base_url,
                resources=len(server.resources),
                truncated=server.truncated,
                error=server.error,
            ),
        ),
        range=TimelineRange(
            start=dated[0].time if dated else None,
            end=max(ends) if ends else None,
        ),
        days=days,
        series=_series(dated, issues),
        spans=_location_spans(dated) + _mention_spans(dated, undated),
        undated=undated,
        superseded=sorted(superseded, key=lambda e: (wall_clock(e.time or ""), e.label, e.id)),
        issues=issues,
    )


def _day(when: str, precision: TimePrecision) -> tuple[str, Literal["year", "month", "date"]]:
    if precision == "year":
        return when, "year"
    if precision == "month":
        return when, "month"
    return when[:10], "date"


def _series(dated: list[TimelineEvent], issues: list[TimelineIssue]) -> list[TimelineSeries]:
    groups: dict[str, dict[str | None, list[TimelineEvent]]] = defaultdict(lambda: defaultdict(list))
    for e in dated:
        if not isinstance(e.value, float) or not e.code or not e.code.code:
            continue
        # Observations, and infusion rates: a titration is a trend, separate single doses are not.
        if e.resource_type == "MedicationAdministration":
            if not (e.unit and e.unit.lower().endswith(_RATE_SUFFIXES)):
                continue
        elif e.resource_type != "Observation":
            continue
        groups[f"{e.code.system or ''}|{e.code.code}"][e.unit].append(e)

    out: list[TimelineSeries] = []
    for key, by_unit in groups.items():
        if len(by_unit) > 1:
            issues.append(
                TimelineIssue(
                    code="mixed_units_split",
                    message=(
                        f"{key} is reported in different units ({', '.join(str(u) for u in by_unit)}); "
                        "one series per unit, values are not converted."
                    ),
                )
            )
        for unit, evs in by_unit.items():
            first = evs[0]
            out.append(
                TimelineSeries(
                    key=key,
                    # drugs as written ("Norepinephrine infusion"); RxNorm displays are lower-case
                    label=(
                        first.code.display
                        if first.code and first.code.display and first.resource_type == "Observation"
                        else first.label
                    ),
                    unit=unit,
                    points=[
                        SeriesPoint(
                            time=e.time or "",
                            time_precision=e.time_precision or "date",
                            value=float(e.value),  # type: ignore[arg-type]
                            event_id=e.id,
                        )
                        for e in evs
                    ],
                )
            )
    return sorted(out, key=lambda s: (s.label, s.unit or ""))


def _location_spans(dated: list[TimelineEvent]) -> list[TimelineSpan]:
    """A stay at a location, from its stated start to its stated end. Never an inferred end."""
    return [
        TimelineSpan(
            key=f"location:{e.id}",
            kind="location",
            label=e.label.removeprefix("Location: "),
            code=None,
            status=e.status,
            start=e.time or "",
            start_precision=e.time_precision or "date",
            end=e.end,
            end_precision=time_precision(e.end) if e.end else None,
            end_stated=bool(e.end),
            basis="stated_period",
            count=1,
            marks=[SpanMark(time=e.time or "", time_precision=e.time_precision or "date", event_id=e.id)],
            pages=sorted({c.page for c in e.citations if c.page is not None}),
        )
        for e in dated
        if LOCATION_MARK in e.id
    ]


# Lanes, in display order; a span kind maps to the resource types it is built from.
_SPAN_SOURCES: dict[str, str] = {"medication": "MedicationAdministration", "condition": "Condition"}
_RATE_SUFFIXES = ("/min", "/h", "/hr")


def _span_key(e: TimelineEvent) -> str:
    concept = f"{e.code.system or ''}|{e.code.code}" if e.code and e.code.code else e.label.strip().lower()
    # A condition's status is part of what is documented (confirmed vs refuted). An administration's status
    # (completed / in-progress) does not make it a different drug.
    return f"{concept}§{e.status or ''}" if e.resource_type == "Condition" else concept


def _mention_spans(dated: list[TimelineEvent], undated: list[UndatedEvent]) -> list[TimelineSpan]:
    """One span per concept (and status) from its first to its last dated mention."""
    out: list[TimelineSpan] = []
    for kind, rtype in _SPAN_SOURCES.items():
        groups: dict[str, list[TimelineEvent]] = defaultdict(list)
        undated_count: dict[str, int] = defaultdict(int)
        for e in dated:
            if e.resource_type == rtype:
                groups[_span_key(e)].append(e)
        for u in undated:
            if u.resource_type == rtype:
                undated_count[_span_key(u)] += 1
        for key, evs in groups.items():
            evs = sorted(evs, key=lambda e: wall_clock(e.time or ""))
            first, last = evs[0], evs[-1]
            # the label as the chart writes it most often (capitalized forms preferred)
            written = Counter(e.label.strip().lower() for e in evs)
            common = max(written, key=lambda w: written[w])
            forms = [e.label.strip() for e in evs if e.label.strip().lower() == common]
            label = next((f for f in forms if f[:1].isupper()), forms[0])
            out.append(
                TimelineSpan(
                    key=f"{kind}:{key}",
                    kind=kind,  # type: ignore[arg-type]
                    label=label,
                    code=first.code,
                    status=first.status if rtype == "Condition" else None,
                    start=first.time or "",
                    start_precision=first.time_precision or "date",
                    end=last.time,
                    end_precision=last.time_precision,
                    end_stated=False,
                    basis="mentions",
                    count=len(evs) + undated_count.get(key, 0),
                    marks=[
                        SpanMark(time=e.time or "", time_precision=e.time_precision or "date", event_id=e.id)
                        for e in evs
                    ],
                    pages=sorted({c.page for e in evs for c in e.citations if c.page is not None}),
                )
            )
    return sorted(out, key=lambda sp: (list(_SPAN_SOURCES).index(sp.kind), wall_clock(sp.start), sp.label))
