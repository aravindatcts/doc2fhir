"""Rules channel: deterministic extraction from the PDF text layer.

Every finding is built from a character span in the page text, so it is grounded by construction
(GroundingStatus.EXACT). Nothing is inferred that is not written on the page:
- a missing unit is only filled in when the concept has a single inherent unit (e.g. heart rate /min);
- a missing timestamp is flagged, never invented;
- negation, family history and "history of" are detected with simple context rules (ConText-style).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from doc2fhir_contracts import (
    Certainty,
    Channel,
    Citation,
    Coding,
    Experiencer,
    Finding,
    FindingKind,
    FindingStatus,
    Issue,
    PatientContext,
    Polarity,
    Severity,
    Stage,
)

from doc2fhir_extract import catalog
from doc2fhir_extract.context import Line as _Line
from doc2fhir_extract.context import (
    datetime_without_year,
    detect_context,
    find_datetime,
    measurement_context,
    negated_qualifier,
    page_date_in,
    sentence_bounds_in_line,
    specimen_quality_problem,
    time_only,
    to_iso_date,
)
from doc2fhir_extract.context import lines as _lines_of
from doc2fhir_extract.flowsheet import extract_flowsheet
from doc2fhir_extract.grounding import make_citation
from doc2fhir_extract.ids import finding_id
from doc2fhir_extract.pdf import PageText

# --------------------------------------------------------------------------- helpers

_UNIT_ALTS = "|".join(re.escape(u) for u in sorted(catalog.UNIT_TO_UCUM, key=len, reverse=True))
# A value is a whole number as written: never the front of a longer number or a decimal ("92" of "92-96"
# must not shrink to "9"), and never the start of a range ("0.5-2.2") or a ratio ("84/50").
_NUMBER = r"\d+(?:\.\d+)?"
_VALUE = rf"(?P<value>{_NUMBER})(?!\d)(?!\.\d)"
_UNIT = rf"(?:\s*(?P<unit>{_UNIT_ALTS})(?![A-Za-z]))?"
_SEP = r"\s*[:=]?\s*"
_WRAPPED_UNIT = re.compile(rf"^\s*(?P<unit>{_UNIT_ALTS})(?![A-Za-z])", re.I)

# A date-time on a line with one of these words is the specimen's time; any other header (Date of Service,
# a note's written time, a section heading) only dates the document, not the measurement.
_SPECIMEN_TIME_LABEL = re.compile(r"\b(collected|drawn|specimen|received|resulted)\b", re.I)
# A time-only statement later than the note's own time by more than this is probably from the day before.
_AMBIGUOUS_AFTER_MINUTES = 60

# Medication administration record (MAR): a header line names the columns; rows below it read
# "<HH:MM> <drug as written> <dose> <route> <status> ...". The text layer collapses column spacing, so a
# row is recognised by its shape (time, drug, dose with a unit, route, status word), not by columns.
_MAR_HEADER = re.compile(r"\bTime\b.*\bMedication\b.*\bDose\b.*\bRoute\b.*\bStatus\b", re.I)
MAR_ADMINISTERED = ("given", "started", "rate change")
_MAR_STATUS = r"Given|Started|Rate change|Stopped|Held|Discontinued|Due|Not given|Refused"
_DOSE_UNIT_ALTS = "|".join(re.escape(u) for u in sorted(catalog.DOSE_UNITS_AS_WRITTEN, key=len, reverse=True))
_MAR_ROW = re.compile(
    rf"^\s*(?P<time>\d{{1,2}}:\d{{2}})\s+(?P<med>[A-Za-z][^\d]*?)\s+"
    rf"(?:(?P<dose>(?P<dval>{_NUMBER})\s*(?P<dunit>{_DOSE_UNIT_ALTS}))|-)\s+"
    rf"(?P<route>[A-Za-z]{{2,6}})\s+(?P<status>{_MAR_STATUS})(?![A-Za-z])",
    re.I,
)
_MAR_ROW_START = re.compile(r"^\s*\d{1,2}:\d{2}\s+[A-Za-z]")

# Procedure notes: a page titled "PROCEDURE NOTE(S)" with one heading per procedure,
# "<procedure> - MM/DD/YYYY HH:MM" (optionally followed by a place in brackets, "(ED)").
_PROC_HEADER = re.compile(r"^\s*PROCEDURE\s+NOTES?\s*$", re.I)
_PROC_HEADING = re.compile(
    r"^\s*(?P<proc>[A-Za-z][A-Za-z0-9 ,/'()-]{1,60}?)\s+[-\u2013]\s+"
    r"(?P<dt>\d{1,2}/\d{1,2}/\d{4}\s+\d{1,2}:\d{2})\s*(?:\([^)]{1,40}\))?\s*$"
)

TIME_SOURCE_STATED = "stated"  # full date-time written with the value or on its specimen header
TIME_SOURCE_PAGE_DATE = "page_date"  # time written with the value, date taken from the page above
TIME_SOURCE_NOTE = "note"  # time of the note/section the value is quoted in


@dataclass
class PageContext:
    """Date-time state carried down the page."""

    last_datetime: str | None = None  # last full date-time stated on a line above
    last_datetime_is_specimen: bool = False
    page_date: str | None = None  # last full date above (YYYY-MM-DD), to date times written without one


@dataclass(frozen=True)
class _LineTime:
    effective: str | None
    source: str | None  # TIME_SOURCE_STATED | TIME_SOURCE_NOTE | None
    stated_time: str | None = None  # 'HH:MM' written on the line whose date is not known
    ambiguous: bool = False


def _minutes_between(a: str, b: str) -> float:
    return (datetime.fromisoformat(a) - datetime.fromisoformat(b)).total_seconds() / 60


def _time_for(line: _Line, pos_in_line: int, ctx: PageContext) -> _LineTime:
    """Effective time for a mention at pos_in_line, and where it came from. Never invents a date.

    1. A full date-time on the line (as before).
    2. In the mention's own sentence: 'MM/DD HH:MM' (year from the page), or one time-only 'at HH:MM' or a
       row stamp (date from the page). A time later than the note's own time could be from the previous day,
       so it gets no date and is flagged.
    3. Otherwise the last full date-time above on the page (a specimen header or the note's time)."""
    dt = find_datetime(line.text)
    if dt:
        return _LineTime(dt, TIME_SOURCE_STATED)
    sl, sr = sentence_bounds_in_line(line, pos_in_line)
    sentence = line.text[sl:sr]
    if ctx.page_date:
        dt = datetime_without_year(sentence, int(ctx.page_date[:4]))
        if dt:
            return _LineTime(dt, TIME_SOURCE_STATED)
    hhmm = time_only(sentence)
    if hhmm:
        if ctx.page_date is None:
            return _LineTime(None, None, stated_time=hhmm)
        candidate = f"{ctx.page_date}T{hhmm}:00"
        if (
            ctx.last_datetime
            and ctx.last_datetime[:10] == ctx.page_date
            and _minutes_between(candidate, ctx.last_datetime) > _AMBIGUOUS_AFTER_MINUTES
        ):
            return _LineTime(None, None, stated_time=hhmm, ambiguous=True)
        return _LineTime(candidate, TIME_SOURCE_PAGE_DATE)
    if ctx.last_datetime:
        source = TIME_SOURCE_STATED if ctx.last_datetime_is_specimen else TIME_SOURCE_NOTE
        return _LineTime(ctx.last_datetime, source)
    return _LineTime(None, None)


def _update_context(text: str, ctx: PageContext) -> None:
    """Only a full date-time (a header such as 'Collected:' or 'Date of Service:') dates the lines below.
    Partial date-times in a sentence ('since 11/10 12:00') only date their own sentence."""
    dt = find_datetime(text)
    if dt:
        ctx.last_datetime = dt
        ctx.last_datetime_is_specimen = _SPECIMEN_TIME_LABEL.search(text) is not None
        ctx.page_date = dt[:10]
        return
    date = page_date_in(text)
    if date:
        ctx.page_date = date
        if ctx.last_datetime and ctx.last_datetime[:10] != date:
            ctx.last_datetime = None  # a new dated section: the earlier time no longer applies


def _time_flags(t: _LineTime) -> list[str]:
    return ["ambiguous_date_for_stated_time"] if t.ambiguous else []


def _time_attributes(t: _LineTime) -> dict[str, str]:
    attrs: dict[str, str] = {}
    if t.effective and t.source:
        attrs["effective_time_source"] = t.source
    if t.stated_time:
        attrs["stated_time"] = t.stated_time
    return attrs


# --------------------------------------------------------------------------- measurements


def _alias_alts(aliases: tuple[str, ...]) -> str:
    return "|".join(re.escape(a) for a in sorted(aliases, key=len, reverse=True))


def _measurement_regex(aliases: tuple[str, ...]) -> re.Pattern[str]:
    return re.compile(
        rf"(?<![A-Za-z])(?P<label>{_alias_alts(aliases)})(?![A-Za-z]){_SEP}{_VALUE}(?!\s*[-/]\s*\d){_UNIT}",
        re.I,
    )


def _range_regex(aliases: tuple[str, ...]) -> re.Pattern[str]:
    return re.compile(
        rf"(?<![A-Za-z])(?P<label>{_alias_alts(aliases)})(?![A-Za-z]){_SEP}{_NUMBER}\s*-\s*{_NUMBER}{_UNIT}",
        re.I,
    )


_MEASUREMENT_REGEXES = [
    (c, _measurement_regex(c.aliases), _range_regex(c.aliases)) for c in catalog.MEASUREMENTS
]
_ALL_LABELS = tuple(a for c in catalog.MEASUREMENTS for a in c.aliases) + catalog.BP_ALIASES
_ANY_LABEL = re.compile(rf"(?<![A-Za-z])(?:{_alias_alts(_ALL_LABELS)})(?![A-Za-z])", re.I)
_BP_REGEX = re.compile(
    r"(?<![A-Za-z])(?P<label>"
    + "|".join(re.escape(a) for a in catalog.BP_ALIASES)
    + r")(?![A-Za-z])"
    + _SEP
    + r"(?P<sys>\d{2,3})\s*/\s*(?P<dia>\d{2,3})(?:\s*(?P<unit>mm\s?hg))?",
    re.I,
)


def _context_flags(page: PageText, line: _Line, s: int, e: int, value_end_in_line: int) -> list[str]:
    """Reasons, most important first, why a measurement is not a plain current result."""
    flags: list[str] = []
    after = line.text[value_end_in_line:]
    nxt = _ANY_LABEL.search(after)
    quality = specimen_quality_problem(after[: nxt.start()] if nxt else after)
    if quality:
        flags.append(quality)
    ctx_reason = measurement_context(page, s, e)
    if ctx_reason:
        flags.append(ctx_reason)
    return flags


def _flag(f: Finding, flags: list[str]) -> Finding:
    """Apply the first flag as the review reason. If the finding already needs review for another reason,
    keep that reason and record the flags as an attribute, so nothing is lost."""
    if not flags:
        return f
    if f.status is FindingStatus.ACCEPTED:
        attrs = dict(f.attributes)
        if len(flags) > 1:
            attrs["also_flagged"] = ",".join(flags[1:])
        return f.model_copy(
            update={"status": FindingStatus.NEEDS_REVIEW, "status_reason": flags[0], "attributes": attrs}
        )
    return f.model_copy(update={"attributes": {**f.attributes, "also_flagged": ",".join(flags)}})


def extract_page(
    *, document_id: str, page: PageText, ctx: PageContext | None = None
) -> tuple[list[Finding], list[Issue]]:
    ctx = ctx or PageContext()
    findings: list[Finding] = []
    issues: list[Issue] = []
    if not page.has_text_layer:
        return findings, issues

    page_lines = _lines_of(page)
    table_findings, table_issues, table_rows = extract_flowsheet(document_id, page, page_lines)
    findings.extend(table_findings)
    issues.extend(table_issues)
    in_mar = in_procedures = False
    for idx, line in enumerate(page_lines):
        if line.start in table_rows:
            continue
        line_findings: list[tuple[int, int, Finding]] = []

        if _PROC_HEADER.match(line.text):
            in_procedures = True
        elif in_procedures and (pm := _PROC_HEADING.match(line.text)):
            proc = _procedure_heading(document_id=document_id, page=page, line=line, m=pm)
            line_findings.append((proc.citations[0].char_start, proc.citations[0].char_end, proc))

        if _MAR_HEADER.search(line.text):
            in_mar = True
        elif in_mar and _MAR_ROW_START.match(line.text):
            row = _mar_row(document_id=document_id, page=page, line=line, ctx=ctx)
            if row is not None:
                line_findings.append((row.citations[0].char_start, row.citations[0].char_end, row))
            else:
                issues.append(
                    Issue(
                        severity=Severity.INFO,
                        stage=Stage.EXTRACT,
                        code="mar_row_not_parsed",
                        message=f"MAR line not read as an administration: '{line.text.strip()[:80]}'.",
                        page=page.page_number,
                    )
                )

        # Blood pressure first: "BP 84/50" -> systolic + diastolic.
        for m in _BP_REGEX.finditer(line.text):
            s, e = line.start + m.start(), line.start + m.end()
            cit = make_citation(document_id=document_id, page=page, start=s, end=e, channel=Channel.RULES)
            lt = _time_for(line, m.start(), ctx)
            flags = _context_flags(page, line, s, e, m.end()) + _time_flags(lt)
            for comp, coding, group in (
                ("systolic", catalog.SYSTOLIC_BP, "sys"),
                ("diastolic", catalog.DIASTOLIC_BP, "dia"),
            ):
                fid = finding_id(document_id, page.page_number, s, e, FindingKind.VITAL, comp)
                f = _measurement_finding(
                    fid=fid,
                    kind=FindingKind.VITAL,
                    label=f"{m['label']} ({comp})",
                    coding=coding,
                    value_text=m[group],
                    unit=m["unit"],
                    unit_ucum="mm[Hg]",
                    effective=lt.effective,
                    citation=cit,
                    status=FindingStatus.ACCEPTED,
                    reason=None if m["unit"] else "unit_not_stated_inherent_unit_applied",
                    attributes=_time_attributes(lt),
                )
                line_findings.append((s, e, _flag(f, flags)))

        next_line = page_lines[idx + 1] if idx + 1 < len(page_lines) else None
        for concept, rx, range_rx in _MEASUREMENT_REGEXES:
            for m in range_rx.finditer(line.text):
                s, e = line.start + m.start(), line.start + m.end()
                if any(s < fe and e > fs for fs, fe, _ in line_findings):
                    continue
                issues.append(
                    Issue(
                        severity=Severity.INFO,
                        stage=Stage.EXTRACT,
                        code="value_range_not_extracted",
                        message=f"'{page.text[s:e]}' is a range, not a single result; not extracted.",
                        page=page.page_number,
                    )
                )
            for m in rx.finditer(line.text):
                s, e = line.start + m.start(), line.start + m.end()
                if any(s < fe and e > fs for fs, fe, _ in line_findings):
                    continue  # overlaps a longer/earlier match
                unit = m["unit"]
                printed = _printed_result_flags(line, m.end()) if unit else {}
                if unit is None and next_line is not None and not line.text[m.end() :].strip():
                    # "Potassium 4.8" at the end of a line, "mmol/L" at the start of the next one.
                    wm = _WRAPPED_UNIT.match(next_line.text)
                    if wm:
                        unit, e = wm["unit"], next_line.start + wm.end("unit")
                ucum = catalog.to_ucum(unit) if unit else concept.default_ucum
                status, reason = FindingStatus.ACCEPTED, None
                mcoding = concept.codes_by_ucum.get(ucum) if ucum else None
                if unit is None and concept.default_ucum is None:
                    status, reason = FindingStatus.NEEDS_REVIEW, "unit_missing"
                    mcoding = None
                elif unit is None:
                    reason = "unit_not_stated_inherent_unit_applied"
                elif mcoding is None:
                    status, reason = FindingStatus.NEEDS_REVIEW, f"unit_not_supported_for_concept:{unit}"
                cit = make_citation(document_id=document_id, page=page, start=s, end=e, channel=Channel.RULES)
                fid = finding_id(document_id, page.page_number, s, e, concept.kind, concept.key)
                lt = _time_for(line, m.start(), ctx)
                f = _measurement_finding(
                    fid=fid,
                    kind=concept.kind,
                    label=m["label"],
                    coding=mcoding,
                    value_text=m["value"],
                    unit=unit,
                    unit_ucum=ucum,
                    effective=lt.effective,
                    citation=cit,
                    status=status,
                    reason=reason,
                    attributes={**_time_attributes(lt), **printed},
                )
                flags = _context_flags(page, line, s, e, m.end()) + _time_flags(lt)
                line_findings.append((s, e, _flag(f, flags)))

        for _, _, f in sorted(line_findings, key=lambda t: t[0]):
            findings.append(f)
            if f.effective_time is None:
                stated = (
                    f" (time {f.attributes['stated_time']} stated, date unknown)"
                    if "stated_time" in f.attributes
                    else ""
                )
                issues.append(
                    Issue(
                        severity=Severity.WARNING,
                        stage=Stage.EXTRACT,
                        code="missing_effective_time",
                        message=f"No date/time found for '{f.citations[0].quote}'{stated}.",
                        finding_id=f.finding_id,
                        page=page.page_number,
                    )
                )
            if f.status is not FindingStatus.ACCEPTED:
                issues.append(
                    Issue(
                        severity=Severity.WARNING,
                        stage=Stage.EXTRACT,
                        code=f.status_reason or "needs_review",
                        message=f"'{f.citations[0].quote}' needs review: {f.status_reason}.",
                        finding_id=f.finding_id,
                        page=page.page_number,
                    )
                )

        findings.extend(_diagnoses_in_line(document_id=document_id, page=page, line=line, ctx=ctx))
        _update_context(line.text, ctx)

    findings.extend(_encounter_events(document_id=document_id, page=page))
    return findings, issues


# What a lab report prints after a result: an abnormal flag and/or the reference range,
# "Lactate 4.6 mmol/L H Ref 0.5-2.2". A lone flag counts only at the end of the line or before "Ref".
_RESULT_TAIL = re.compile(
    r"[ \t]*(?:(?P<flag>HH|LL|H|L|A)(?=[ \t]+Ref|[ \t]*$|[ \t]*\r))?[ \t]*"
    r"(?P<ref>Ref(?:erence)?(?:[ \t]+range)?[ \t]*:?[ \t]*(?P<lo>\d+(?:\.\d+)?)[ \t]*[-\u2013][ \t]*"
    r"(?P<hi>\d+(?:\.\d+)?))?"
)


def _printed_result_flags(line: _Line, after: int) -> dict[str, str]:
    """The flag and reference range printed with a result, as written, with their page offsets."""
    m = _RESULT_TAIL.match(line.text, after)
    out: dict[str, str] = {}
    if m is None:
        return out
    if m["flag"]:
        out["interpretation"] = m["flag"]
        out["interpretation_chars"] = f"{line.start + m.start('flag')}-{line.start + m.end('flag')}"
    if m["ref"]:
        out["reference_range"] = f"{m['lo']}-{m['hi']}"
        out["reference_range_text"] = m["ref"]
        out["reference_range_chars"] = f"{line.start + m.start('ref')}-{line.start + m.end('ref')}"
    return out


def _measurement_finding(
    *,
    fid: str,
    kind: FindingKind,
    label: str,
    coding: Coding | None,
    value_text: str,
    unit: str | None,
    unit_ucum: str | None,
    effective: str | None,
    citation: Citation,
    status: FindingStatus,
    reason: str | None,
    attributes: dict[str, str],
) -> Finding:
    return Finding(
        finding_id=fid,
        kind=kind,
        label=label.strip(),
        code=coding,
        value=float(value_text),
        value_text=value_text,
        unit=unit,
        unit_ucum=unit_ucum,
        effective_time=effective,
        citations=[citation],
        status=status,
        status_reason=reason,
        attributes=dict(attributes),
    )


# --------------------------------------------------------------------------- diagnoses


def _diagnoses_in_line(*, document_id: str, page: PageText, line: _Line, ctx: PageContext) -> list[Finding]:
    out: list[Finding] = []
    taken: list[tuple[int, int]] = []
    for concept in catalog.DIAGNOSES:
        alts = "|".join(re.escape(a) for a in sorted(concept.aliases, key=len, reverse=True))
        for m in re.finditer(rf"(?<![A-Za-z])(?:{alts})(?![A-Za-z])", line.text, re.I):
            ls, le = m.start(), m.end()
            if any(ls < te and le > ts for ts, te in taken):
                continue
            taken.append((ls, le))
            mc = detect_context(page, line.start + ls, line.start + le)
            polarity, certainty, experiencer = mc.polarity, mc.certainty, mc.experiencer
            historical = mc.historical

            status, reason = FindingStatus.ACCEPTED, None
            lt = _time_for(line, ls, ctx)
            attrs = _time_attributes(lt)
            if experiencer is Experiencer.FAMILY:
                status, reason = FindingStatus.NEEDS_REVIEW, "family_history_mention"
            elif historical:
                status, reason = FindingStatus.NEEDS_REVIEW, "historical_mention"
            elif certainty is Certainty.SUSPECTED:
                status, reason = FindingStatus.NEEDS_REVIEW, "uncertain_mention"
            elif polarity is Polarity.NEGATED and (qualifier := negated_qualifier(line, ls)):
                # "Ruled out: MRSA pneumonia" refutes MRSA pneumonia, not pneumonia.
                status, reason = FindingStatus.NEEDS_REVIEW, "qualified_term_negated"
                attrs["qualifier"] = qualifier

            s, e = line.start + ls, line.start + le
            out.append(
                Finding(
                    finding_id=finding_id(
                        document_id, page.page_number, s, e, FindingKind.DIAGNOSIS, concept.key
                    ),
                    kind=FindingKind.DIAGNOSIS,
                    label=m.group(0),
                    code=concept.codings[0] if concept.codings else None,
                    effective_time=lt.effective,
                    polarity=polarity,
                    experiencer=experiencer,
                    certainty=certainty,
                    citations=[
                        make_citation(
                            document_id=document_id, page=page, start=s, end=e, channel=Channel.RULES
                        )
                    ],
                    status=status,
                    status_reason=reason,
                    attributes=attrs,
                )
            )
    return out


def _mar_row(*, document_id: str, page: PageText, line: _Line, ctx: PageContext) -> Finding | None:
    """One MAR administration. Only Given / Started / Rate change are accepted: a held, discontinued, due or
    refused dose is kept for review, never converted as given."""
    m = _MAR_ROW.match(line.text)
    if m is None:
        return None
    s, e = line.start + m.start("med"), line.start + m.end("status")
    med = m["med"].strip()
    term = catalog.find_medication_term(med)
    status_word = " ".join(m["status"].split())
    reasons: list[str] = []
    if term is None:
        reasons.append("concept_not_in_catalog")
    if status_word.lower() not in MAR_ADMINISTERED:
        reasons.append(f"medication_not_administered:{status_word}")
    hhmm = m["time"].zfill(5)
    lt = (
        _LineTime(f"{ctx.page_date}T{hhmm}:00", TIME_SOURCE_PAGE_DATE)
        if ctx.page_date
        else _LineTime(None, None, stated_time=hhmm)
    )
    route = m["route"]
    attrs = {**_time_attributes(lt), "route": route, "mar_status": status_word}
    if m["dose"]:
        attrs["dose_text"] = m["dose"]
    elif not reasons:
        reasons.append("dose_not_stated")
    unit = m["dunit"]
    return Finding(
        finding_id=finding_id(
            document_id,
            page.page_number,
            s,
            e,
            FindingKind.MEDICATION,
            term.concept.key if term else med.lower(),
        ),
        kind=FindingKind.MEDICATION,
        label=med,
        code=term.concept.codings[0] if term and term.concept.codings else None,
        value=float(m["dval"]) if m["dval"] else None,
        value_text=m["dval"],
        unit=unit,
        unit_ucum=catalog.dose_to_ucum(unit),
        effective_time=lt.effective,
        citations=[make_citation(document_id=document_id, page=page, start=s, end=e, channel=Channel.RULES)],
        status=FindingStatus.NEEDS_REVIEW if reasons else FindingStatus.ACCEPTED,
        status_reason=";".join(reasons) or None,
        attributes=attrs,
    )


def _procedure_heading(*, document_id: str, page: PageText, line: _Line, m: re.Match[str]) -> Finding:
    """A procedure-note heading states that the procedure was done, and when. A procedure outside the
    catalog is kept for review."""
    s, e = line.start + m.start("proc"), line.start + m.end("dt")
    name = m["proc"].strip()
    term = catalog.find_procedure_term(name)
    effective = find_datetime(m["dt"])
    reasons = [] if term else ["concept_not_in_catalog"]
    if effective is None:
        reasons.append("procedure_time_not_read")
    return Finding(
        finding_id=finding_id(
            document_id,
            page.page_number,
            s,
            e,
            FindingKind.PROCEDURE,
            term.concept.key if term else name.lower(),
        ),
        kind=FindingKind.PROCEDURE,
        label=name,
        code=term.concept.codings[0] if term and term.concept.codings else None,
        effective_time=effective,
        citations=[make_citation(document_id=document_id, page=page, start=s, end=e, channel=Channel.RULES)],
        status=FindingStatus.NEEDS_REVIEW if reasons else FindingStatus.ACCEPTED,
        status_reason=";".join(reasons) or None,
        attributes={
            "status": "performed",
            "procedure_heading": "true",
            **({"effective_time_source": TIME_SOURCE_STATED} if effective else {}),
        },
    )


# --------------------------------------------------------------------------- encounter events

_DT = r"\d{1,2}/\d{1,2}/\d{4}[ \t]+\d{1,2}:\d{2}"
# "11/09/2026 07:20 Admitted to Medical ICU, bed 12" (a dated line in an encounter timeline)
_ENC_LINE = re.compile(
    rf"^[ \t]*(?P<dt>{_DT})[ \t]+(?P<phrase>(?P<verb>Arrival in|Arrived (?:in|at)|Admitted to|Transferred to|"
    r"Discharged(?: to)?)[ \t]+(?P<loc>[^\r\n]+?))(?:[ \t]+by[ \t][^\r\n]*)?[ \t]*\r?$",
    re.M | re.I,
)
_ENC_VERB = {
    "arrival in": "arrival",
    "arrived in": "arrival",
    "arrived at": "arrival",
    "admitted to": "admission",
}
# "Arrival: 11/09/2026 04:58 (ED)", "ICU admit: …", "ICU transfer out: …", "Discharge: …" (face-sheet fields)
_ENC_FIELD = re.compile(
    rf"(?<![A-Za-z])(?P<label>Arrival|ICU admit|Admission|Admit|ICU transfer out|Discharged?)[ \t]*:[ \t]*"
    rf"(?P<dt>{_DT})(?:[ \t]*\((?P<loc>[^)\r\n]{{1,40}})\))?",
    re.I,
)
_ENC_FIELD_EVENT: dict[str, tuple[str, str | None]] = {
    "arrival": ("arrival", None),
    "icu admit": ("admission", "ICU"),
    "admission": ("admission", None),
    "admit": ("admission", None),
    "icu transfer out": ("transfer_out", "ICU"),
    "discharge": ("discharge", None),
    "discharged": ("discharge", None),
}
_ENC_ID = re.compile(
    r"(?<![A-Za-z])Encounter(?:[ \t]+(?:id|number|no\.?))?[ \t]*[:#][ \t]*(?P<v>[A-Z0-9][A-Z0-9-]{2,})", re.I
)


def _encounter_events(*, document_id: str, page: PageText) -> list[Finding]:
    """Arrivals, admissions, transfers and discharges stated with a full date-time. The same event stated
    twice on the page (a face-sheet field and a timeline line) is one finding citing both; the more specific
    location as written is kept. Nothing is inferred: no end of a stay unless an end is stated."""
    enc_id = m["v"] if (m := _ENC_ID.search(page.text)) else None
    raw: list[tuple[str, str, str | None, str, int, int]] = []  # event, time, location, label, start, end
    for m in _ENC_LINE.finditer(page.text):
        when = find_datetime(m["dt"])
        verb = " ".join(m["verb"].lower().split())
        event = _ENC_VERB.get(verb) or ("transfer" if verb.startswith("transferred") else "discharge")
        if when:
            raw.append(
                (event, when, m["loc"].strip(" .,;"), m["phrase"].strip(), m.start("dt"), m.end("phrase"))
            )
    for m in _ENC_FIELD.finditer(page.text):
        when = find_datetime(m["dt"])
        event, fixed_loc = _ENC_FIELD_EVENT[" ".join(m["label"].lower().split())]
        if when:
            loc = m["loc"].strip() if m["loc"] else fixed_loc
            raw.append((event, when, loc, m["label"], m.start("label"), m.end()))

    groups: dict[tuple[str, str], list[tuple[str, str, str | None, str, int, int]]] = {}
    for r in raw:
        groups.setdefault((r[0], r[1]), []).append(r)
    out: list[Finding] = []
    for (event, when), rs in groups.items():
        rs.sort(key=lambda r: (-len(r[2] or ""), r[4]))
        _, _, loc, label, s, e = rs[0]
        attrs = {"event": event, "effective_time_source": TIME_SOURCE_STATED}
        if loc:
            attrs["location"] = loc
        if enc_id:
            attrs["encounter_id"] = enc_id
        out.append(
            Finding(
                finding_id=finding_id(document_id, page.page_number, s, e, FindingKind.ENCOUNTER, event),
                kind=FindingKind.ENCOUNTER,
                label=label,
                effective_time=when,
                citations=[
                    make_citation(
                        document_id=document_id, page=page, start=rs_, end=re_, channel=Channel.RULES
                    )
                    for *_, rs_, re_ in rs
                ],
                status=FindingStatus.ACCEPTED,
                attributes=attrs,
            )
        )
    return sorted(out, key=lambda f: (f.effective_time or "", f.citations[0].char_start))


# --------------------------------------------------------------------------- patient identity

_MRN = re.compile(r"\bMRN\s*[:#]?\s*(?P<v>[A-Z0-9][A-Z0-9-]{2,})", re.I)
_NAME = re.compile(
    r"\bPatient(?:\s+Name)?\s*:\s*(?P<v>[A-Za-z][A-Za-z ,.'-]*?)(?=\s{2,}|\s+MRN\b|\s+DOB\b|$)", re.M
)
_DOB = re.compile(r"\b(?:DOB|Date of Birth)\s*:\s*(?P<v>\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4})", re.I)


def extract_patient(*, document_id: str, pages: list[PageText]) -> tuple[PatientContext | None, list[Issue]]:
    """First MRN / name / DOB found in the document, each with a citation. Conflicting MRNs are flagged."""
    mrn = name = dob = None
    cits: list[Citation] = []
    issues: list[Issue] = []
    mrns_seen: set[str] = set()
    for page in pages:
        if not page.has_text_layer:
            continue
        for m in _MRN.finditer(page.text):
            mrns_seen.add(m["v"])
            if mrn is None:
                mrn = m["v"]
                cits.append(_cit(document_id, page, m))
        if name is None and (m2 := _NAME.search(page.text)):
            name = m2["v"].strip(" ,")
            cits.append(_cit(document_id, page, m2))
        if dob is None and (m3 := _DOB.search(page.text)):
            dob = to_iso_date(m3["v"])
            cits.append(_cit(document_id, page, m3))
    if len(mrns_seen) > 1:
        issues.append(
            Issue(
                severity=Severity.ERROR,
                stage=Stage.EXTRACT,
                code="multiple_patient_identifiers",
                message=f"Document contains more than one MRN: {sorted(mrns_seen)}.",
            )
        )
    if mrn is None:
        issues.append(
            Issue(
                severity=Severity.ERROR,
                stage=Stage.EXTRACT,
                code="patient_mrn_not_found",
                message="No MRN found; findings cannot be linked to a patient.",
            )
        )
        return None, issues
    return PatientContext(mrn=mrn, name=name, birth_date=dob, citations=cits), issues


def _cit(document_id: str, page: PageText, m: re.Match[str]) -> Citation:
    return make_citation(
        document_id=document_id, page=page, start=m.start("v"), end=m.end("v"), channel=Channel.RULES
    )
