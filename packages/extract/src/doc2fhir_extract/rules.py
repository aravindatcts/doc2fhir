"""Rules channel: deterministic extraction from the PDF text layer.

Every finding is built from a character span in the page text, so it is grounded by construction
(GroundingStatus.EXACT). Nothing is inferred that is not written on the page:
- a missing unit is only filled in when the concept has a single inherent unit (e.g. heart rate /min);
- a missing timestamp is flagged, never invented;
- negation, family history and "history of" are detected with simple context rules (ConText-style).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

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
from doc2fhir_extract.grounding import make_citation
from doc2fhir_extract.pdf import PageText

# --------------------------------------------------------------------------- helpers

_UNIT_ALTS = "|".join(re.escape(u) for u in sorted(catalog.UNIT_TO_UCUM, key=len, reverse=True))
_VALUE = r"(?P<value>\d+(?:\.\d+)?)"
_UNIT = rf"(?:\s*(?P<unit>{_UNIT_ALTS})(?![A-Za-z]))?"
_SEP = r"\s*[:=]?\s*"

_DATETIME_PATTERNS = (
    re.compile(r"(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})[ T](?P<H>\d{1,2}):(?P<M>\d{2})"),
    re.compile(r"(?P<m>\d{1,2})/(?P<d>\d{1,2})/(?P<y>\d{4})\s+(?P<H>\d{1,2}):(?P<M>\d{2})"),
)
_DATE_PATTERNS = (
    re.compile(r"(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})"),
    re.compile(r"(?P<m>\d{1,2})/(?P<d>\d{1,2})/(?P<y>\d{4})"),
)

_NEG_PRE = re.compile(
    r"\b(no evidence of|negative for|ruled out|rule out|r/o|no|not|denies|denied|without|free of)\b",
    re.I,
)
_NEG_POST = re.compile(r"\b(ruled out|was excluded|excluded|not present)\b", re.I)
_SUSPECT_PRE = re.compile(r"\b(possible|probable|suspected|suspect|concern for|likely|rule out|r/o)\b", re.I)
_TERMINATOR = re.compile(r"\b(but|however|although|except)\b", re.I)
_FAMILY = re.compile(
    r"\b(family history|fhx|fh:|mother|father|sister|brother|grandmother|grandfather|aunt|uncle)\b", re.I
)
_HISTORY = re.compile(r"\b(history of|h/o|hx of|past medical history|pmh|prior)\b", re.I)

# "rule out" / "r/o" express uncertainty, not negation.
_UNCERTAIN_NOT_NEGATION = {"rule out", "r/o"}


def finding_id(document_id: str, page: int, start: int, end: int, kind: str, key: str) -> str:
    raw = f"{document_id}:{page}:{start}:{end}:{kind}:{key}"
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


@dataclass(frozen=True)
class _Line:
    start: int
    end: int
    text: str


def _lines(page: PageText) -> list[_Line]:
    out: list[_Line] = []
    for m in re.finditer(r"[^\r\n]+", page.text):
        out.append(_Line(m.start(), m.end(), m.group(0)))
    return out


def _sentence_bounds(line: _Line, pos_in_line: int) -> tuple[int, int]:
    """Sentence containing pos_in_line, bounded by '.', ';' or line ends (decimal points ignored)."""
    seps = [m.start() for m in re.finditer(r"(?<!\d)[.;](?!\d)", line.text)]
    left = max([s + 1 for s in seps if s < pos_in_line], default=0)
    right = min([s for s in seps if s >= pos_in_line], default=len(line.text))
    return left, right


def _to_iso_datetime(m: re.Match[str]) -> str:
    return f"{int(m['y']):04d}-{int(m['m']):02d}-{int(m['d']):02d}T{int(m['H']):02d}:{int(m['M']):02d}:00"


def _find_datetime(text: str) -> str | None:
    for pat in _DATETIME_PATTERNS:
        m = pat.search(text)
        if m:
            return _to_iso_datetime(m)
    return None


def _to_iso_date(text: str) -> str | None:
    for pat in _DATE_PATTERNS:
        m = pat.search(text)
        if m:
            return f"{int(m['y']):04d}-{int(m['m']):02d}-{int(m['d']):02d}"
    return None


@dataclass
class _Context:
    """Most recent date-time seen on the page above the current line (e.g. 'Collected: ...')."""

    last_datetime: str | None = None


# --------------------------------------------------------------------------- measurements


def _measurement_regex(aliases: tuple[str, ...]) -> re.Pattern[str]:
    alias_alts = "|".join(re.escape(a) for a in sorted(aliases, key=len, reverse=True))
    # Value must not be the start of a range ("0.5-2.2") or a ratio ("84/50").
    return re.compile(
        rf"(?<![A-Za-z])(?P<label>{alias_alts})(?![A-Za-z]){_SEP}{_VALUE}(?!\s*[-/]\s*\d){_UNIT}",
        re.I,
    )


_MEASUREMENT_REGEXES = [(c, _measurement_regex(c.aliases)) for c in catalog.MEASUREMENTS]
_BP_REGEX = re.compile(
    r"(?<![A-Za-z])(?P<label>"
    + "|".join(re.escape(a) for a in catalog.BP_ALIASES)
    + r")(?![A-Za-z])"
    + _SEP
    + r"(?P<sys>\d{2,3})\s*/\s*(?P<dia>\d{2,3})(?:\s*(?P<unit>mm\s?hg))?",
    re.I,
)


def extract_page(
    *, document_id: str, page: PageText, ctx: _Context | None = None
) -> tuple[list[Finding], list[Issue]]:
    ctx = ctx or _Context()
    findings: list[Finding] = []
    issues: list[Issue] = []
    if not page.has_text_layer:
        return findings, issues

    for line in _lines(page):
        line_dt = _find_datetime(line.text)
        effective = line_dt or ctx.last_datetime
        line_findings: list[tuple[int, int, Finding]] = []

        # Blood pressure first: "BP 84/50" -> systolic + diastolic.
        for m in _BP_REGEX.finditer(line.text):
            s, e = line.start + m.start(), line.start + m.end()
            cit = make_citation(document_id=document_id, page=page, start=s, end=e, channel=Channel.RULES)
            for comp, coding, group in (
                ("systolic", catalog.SYSTOLIC_BP, "sys"),
                ("diastolic", catalog.DIASTOLIC_BP, "dia"),
            ):
                fid = finding_id(document_id, page.page_number, s, e, FindingKind.VITAL, comp)
                line_findings.append(
                    (
                        s,
                        e,
                        _measurement_finding(
                            fid=fid,
                            kind=FindingKind.VITAL,
                            label=f"{m['label']} ({comp})",
                            coding=coding,
                            value_text=m[group],
                            unit=m["unit"],
                            unit_ucum="mm[Hg]",
                            effective=effective,
                            citation=cit,
                            status=FindingStatus.ACCEPTED,
                            reason=None if m["unit"] else "unit_not_stated_inherent_unit_applied",
                        ),
                    )
                )

        for concept, rx in _MEASUREMENT_REGEXES:
            for m in rx.finditer(line.text):
                s, e = line.start + m.start(), line.start + m.end()
                if any(s < fe and e > fs for fs, fe, _ in line_findings):
                    continue  # overlaps a longer/earlier match
                unit = m["unit"]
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
                line_findings.append(
                    (
                        s,
                        e,
                        _measurement_finding(
                            fid=fid,
                            kind=concept.kind,
                            label=m["label"],
                            coding=mcoding,
                            value_text=m["value"],
                            unit=unit,
                            unit_ucum=ucum,
                            effective=effective,
                            citation=cit,
                            status=status,
                            reason=reason,
                        ),
                    )
                )

        for _, _, f in sorted(line_findings, key=lambda t: t[0]):
            findings.append(f)
            if f.effective_time is None:
                issues.append(
                    Issue(
                        severity=Severity.WARNING,
                        stage=Stage.EXTRACT,
                        code="missing_effective_time",
                        message=f"No date/time found for '{f.citations[0].quote}'.",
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

        findings.extend(
            _diagnoses_in_line(document_id=document_id, page=page, line=line, effective=effective)
        )

        if line_dt:
            ctx.last_datetime = line_dt

    return findings, issues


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
    )


# --------------------------------------------------------------------------- diagnoses


def _diagnoses_in_line(
    *, document_id: str, page: PageText, line: _Line, effective: str | None
) -> list[Finding]:
    out: list[Finding] = []
    taken: list[tuple[int, int]] = []
    for concept in catalog.DIAGNOSES:
        alts = "|".join(re.escape(a) for a in sorted(concept.aliases, key=len, reverse=True))
        for m in re.finditer(rf"(?<![A-Za-z])(?:{alts})(?![A-Za-z])", line.text, re.I):
            ls, le = m.start(), m.end()
            if any(ls < te and le > ts for ts, te in taken):
                continue
            taken.append((ls, le))
            sent_l, sent_r = _sentence_bounds(line, ls)
            before = line.text[sent_l:ls]
            after = line.text[le:sent_r]

            polarity, certainty = Polarity.AFFIRMED, Certainty.CERTAIN
            neg = list(_NEG_PRE.finditer(before))
            if neg:
                trig = neg[-1]
                terminated = _TERMINATOR.search(before[trig.end() :]) is not None
                if not terminated:
                    if trig.group(1).lower() in _UNCERTAIN_NOT_NEGATION:
                        certainty = Certainty.SUSPECTED
                    else:
                        polarity = Polarity.NEGATED
            if _NEG_POST.search(after):
                polarity = Polarity.NEGATED
            if polarity is Polarity.AFFIRMED and _SUSPECT_PRE.search(before):
                certainty = Certainty.SUSPECTED

            experiencer = Experiencer.FAMILY if _FAMILY.search(line.text[:ls]) else Experiencer.PATIENT
            historical = _HISTORY.search(before) is not None

            status, reason = FindingStatus.ACCEPTED, None
            if experiencer is Experiencer.FAMILY:
                status, reason = FindingStatus.NEEDS_REVIEW, "family_history_mention"
            elif historical:
                status, reason = FindingStatus.NEEDS_REVIEW, "historical_mention"
            elif certainty is Certainty.SUSPECTED:
                status, reason = FindingStatus.NEEDS_REVIEW, "uncertain_mention"

            s, e = line.start + ls, line.start + le
            out.append(
                Finding(
                    finding_id=finding_id(
                        document_id, page.page_number, s, e, FindingKind.DIAGNOSIS, concept.key
                    ),
                    kind=FindingKind.DIAGNOSIS,
                    label=m.group(0),
                    code=concept.codings[0] if concept.codings else None,
                    effective_time=effective,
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
                )
            )
    return out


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
            dob = _to_iso_date(m3["v"])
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
