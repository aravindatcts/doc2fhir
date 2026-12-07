"""Pure FHIR-to-timeline projection, span construction, and multi-run merging (no I/O)."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any, Literal

from doc2fhir_fhir.citations import (
    EXT_CITATION,
    EXT_STATED_TIME,
    ID_DOCUMENT,
    ID_FINDING,
    ID_MRN,
    TAG_EFFECTIVE_TIME_SOURCE,
)

from doc2fhir_api.domain.timeline_models import (
    LOCATION_MARK,
    NOT_EVENTS,
    Category,
    CodeRef,
    Flag,
    ReferenceRange,
    ReviewEvent,
    RunInput,
    RunRef,
    RunSource,
    ServerSnapshot,
    ServerSource,
    Source,
    SpanMark,
    SupersededEvent,
    TimelineCitation,
    TimelineDay,
    TimelineEvent,
    TimelineIssue,
    TimelinePatient,
    TimelineRange,
    TimelineResponse,
    TimelineSources,
    TimelineSpan,
    TimePrecision,
    UndatedEvent,
)
from doc2fhir_api.domain.timeline_series import build_series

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

_CATEGORY_BY_KIND: dict[str, Category] = {
    "lab": "lab",
    "vital": "vital",
    "diagnosis": "condition",
    "medication": "medication",
    "procedure": "procedure",
    "encounter": "encounter",
}

_PRINTED_FLAG: dict[str, Flag] = {"H": "high", "HH": "high", "L": "low", "LL": "low", "A": "abnormal"}

_TZ = re.compile(r"(Z|[+-]\d{2}:\d{2})$")
_YEAR = re.compile(r"^\d{4}$")
_MONTH = re.compile(r"^\d{4}-\d{2}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")


def _get(res: dict[str, Any], path: str) -> Any:
    cur: Any = res
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def _stated_at(res: dict[str, Any], path: str) -> str | None:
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
    """Sort key: the time as written, without zone or fractional seconds."""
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


def _unit_code(res: dict[str, Any]) -> str | None:
    if res.get("resourceType") == "MedicationAdministration":
        dosage = res.get("dosage") or {}
        q = dosage.get("rateQuantity") or dosage.get("dose")
    else:
        q = res.get("valueQuantity")
    return q.get("code") if isinstance(q, dict) else None


def _interpretation(res: dict[str, Any]) -> str | None:
    for concept in res.get("interpretation") or []:
        coding = (concept.get("coding") or [{}])[0]
        return str(coding.get("code") or concept.get("text") or "") or None
    return None


def _reference_range(res: dict[str, Any]) -> ReferenceRange | None:
    for rng in res.get("referenceRange") or []:
        low, high = rng.get("low") or {}, rng.get("high") or {}
        if low.get("value") is None and high.get("value") is None:
            continue
        return ReferenceRange(
            low=low.get("value"),
            high=high.get("value"),
            unit=low.get("unit") or high.get("unit") or low.get("code") or high.get("code"),
            text=rng.get("text"),
        )
    return None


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
    printed = _interpretation(res)
    flag = _PRINTED_FLAG.get(printed or "")
    return TimelineEvent(
        id=key,
        resource_type=rtype,
        category=_category(res),
        label=_label(res, concept),
        code=_first_coding(concept),
        value=value,
        unit=unit,
        unit_code=_unit_code(res),
        status=_status(res),
        interpretation=printed,
        reference_range=_reference_range(res),
        flag=flag,
        flag_basis="printed" if flag else None,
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


def location_events(res: dict[str, Any], source: Source, issues: list[TimelineIssue]) -> list[TimelineEvent]:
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


def review_events(findings: dict[str, Any] | None) -> list[ReviewEvent]:
    out: list[ReviewEvent] = []
    for f in (findings or {}).get("findings", []):
        if f.get("status") != "needs_review":
            continue
        when = f.get("effective_time")
        precision = time_precision(when) if isinstance(when, str) else None
        code = f.get("code") or None
        value = f.get("value") if f.get("value") is not None else f.get("value_text")
        citations = [
            TimelineCitation(
                document_id=c.get("document_id"),
                page=c.get("page"),
                char_start=c.get("char_start"),
                char_end=c.get("char_end"),
                quote=c.get("quote"),
                channel=c.get("channel"),
                grounding_status=c.get("grounding_status"),
                bboxes=[[b["x0"], b["y0"], b["x1"], b["y1"]] for b in c.get("bboxes", [])],
            )
            for c in f.get("citations", [])
        ]
        out.append(
            ReviewEvent(
                id=f"Finding/{f.get('finding_id')}",
                resource_type="Finding",
                category=_CATEGORY_BY_KIND.get(str(f.get("kind")), "other"),
                label=str(f.get("label") or ""),
                code=CodeRef(**{k: code.get(k) for k in ("system", "code", "display")}) if code else None,
                value=float(value) if isinstance(value, int | float) else value,
                unit=f.get("unit"),
                unit_code=f.get("unit_ucum"),
                status="needs_review",
                time=when if precision else None,
                time_precision=precision,
                time_field="effective_time" if precision else None,
                time_source=(f.get("attributes") or {}).get("effective_time_source"),
                sources=["run"],
                finding_id=f.get("finding_id"),
                citations=citations,
                cited=bool(citations),
                reason=f.get("status_reason") or "needs_review",
            )
        )
    return sorted(out, key=lambda e: (e.time is None, wall_clock(e.time or ""), e.category, e.label))


def _review_spans(review: list[ReviewEvent]) -> list[TimelineSpan]:
    by_cat: dict[str, list[ReviewEvent]] = defaultdict(list)
    for e in review:
        by_cat[e.category].append(e)
    out: list[TimelineSpan] = []
    for cat, evs in sorted(by_cat.items()):
        dated = [e for e in evs if e.time]
        if not dated:
            continue
        out.append(
            TimelineSpan(
                key=f"review:{cat}",
                kind="review",
                label=cat,
                start=dated[0].time or "",
                start_precision=dated[0].time_precision or "date",
                end=dated[-1].time,
                end_precision=dated[-1].time_precision,
                basis="marks",
                count=len(evs),
                marks=[
                    SpanMark(time=e.time or "", time_precision=e.time_precision or "date", event_id=e.id)
                    for e in dated
                ],
                pages=sorted({c.page for e in evs for c in e.citations if c.page is not None}),
            )
        )
    return out


def _day(when: str, precision: TimePrecision) -> tuple[str, Literal["year", "month", "date"]]:
    if precision == "year":
        return when, "year"
    if precision == "month":
        return when, "month"
    return when[:10], "date"


def _location_spans(dated: list[TimelineEvent]) -> list[TimelineSpan]:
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


_MentionKind = Literal["medication", "condition"]
_SPAN_SOURCES: tuple[tuple[_MentionKind, str], ...] = (
    ("medication", "MedicationAdministration"),
    ("condition", "Condition"),
)
_SPAN_ORDER: dict[str, int] = {kind: idx for idx, (kind, _) in enumerate(_SPAN_SOURCES)}


def _span_key(e: TimelineEvent) -> str:
    concept = f"{e.code.system or ''}|{e.code.code}" if e.code and e.code.code else e.label.strip().lower()
    return f"{concept}§{e.status or ''}" if e.resource_type == "Condition" else concept


def _mention_spans(dated: list[TimelineEvent], undated: list[UndatedEvent]) -> list[TimelineSpan]:
    out: list[TimelineSpan] = []
    for kind, rtype in _SPAN_SOURCES:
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
            written = Counter(e.label.strip().lower() for e in evs)
            common = max(written, key=lambda w: written[w])
            forms = [e.label.strip() for e in evs if e.label.strip().lower() == common]
            label = next((f for f in forms if f[:1].isupper()), forms[0])
            out.append(
                TimelineSpan(
                    key=f"{kind}:{key}",
                    kind=kind,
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
    return sorted(out, key=lambda sp: (_SPAN_ORDER.get(sp.kind, 99), wall_clock(sp.start), sp.label))


def build_timeline(
    run_id: str,
    bundle: dict[str, Any],
    server: ServerSnapshot,
    findings: dict[str, Any] | None = None,
) -> TimelineResponse:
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

    dated_raw = sorted(
        (e for e in events.values() if e.time is not None and e.time_precision is not None),
        key=lambda e: (wall_clock(e.time or ""), e.category, e.label, e.id),
    )
    series, computed_flags = build_series(dated_raw, issues, sort_key=wall_clock)
    dated = [
        e.model_copy(update={"flag": computed_flags[e.id][0], "flag_basis": computed_flags[e.id][1]})
        if e.id in computed_flags
        else e
        for e in dated_raw
    ]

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
        if e.time is None or e.time_precision is None:
            continue
        day, day_precision = _day(e.time, e.time_precision)
        if days and days[-1].date == day:
            days[-1].events.append(e)
        else:
            days.append(TimelineDay(date=day, precision=day_precision, events=[e]))

    review = review_events(findings)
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
                fetched_at=server.fetched_at,
                cached=server.cached,
            ),
        ),
        range=TimelineRange(
            start=dated[0].time if dated else None,
            end=max(ends) if ends else None,
        ),
        days=days,
        series=series,
        spans=_location_spans(dated) + _mention_spans(dated, undated) + _review_spans(review),
        undated=undated,
        superseded=sorted(superseded, key=lambda e: (wall_clock(e.time or ""), e.label, e.id)),
        review=review,
        issues=issues,
    )


def _document_id(bundle: dict[str, Any]) -> str | None:
    for res in bundle_resources(bundle):
        if res.get("resourceType") == "DocumentReference":
            for i in res.get("identifier", []):
                if i.get("system") == ID_DOCUMENT and i.get("value"):
                    return str(i["value"])
    return None


def merge_runs(
    runs: list[RunInput],
) -> tuple[dict[str, Any], dict[str, Any], list[RunRef], list[TimelineIssue]]:
    latest: dict[str, RunInput] = {}
    issues: list[TimelineIssue] = []
    for r in sorted(runs, key=lambda r: (r.created_at, r.run_id)):
        doc = _document_id(r.bundle) or f"run:{r.run_id}"
        if doc in latest:
            issues.append(
                TimelineIssue(
                    code="earlier_run_of_same_document_skipped",
                    message=(
                        f"Run {latest[doc].run_id} read the same document as the later run {r.run_id}; "
                        "only the later run is used."
                    ),
                )
            )
        latest[doc] = r
    used = sorted(latest.items(), key=lambda kv: (kv[1].created_at, kv[1].run_id))
    resources: dict[str, dict[str, Any]] = {}
    findings: list[dict[str, Any]] = []
    for _, r in used:
        for res in bundle_resources(r.bundle):
            resources[f"{res.get('resourceType')}/{res.get('id')}"] = res
        findings.extend((r.findings or {}).get("findings", []))
    bundle = {
        "resourceType": "Bundle",
        "type": "collection",
        "entry": [{"resource": x} for x in resources.values()],
    }
    refs = [
        RunRef(run_id=r.run_id, filename=r.filename, document_id=doc, created_at=r.created_at)
        for doc, r in used
    ]
    return bundle, {"findings": findings}, refs, issues
