"""Deterministic text context shared by all channels.

- Lines and sentences of a page, with character offsets into PageText.text.
- Date/time statements and the effective time that applies at a position.
- ConText-style detection of negation, uncertainty, family history and historical mentions for a span.

The rules channel uses this to set context; the LLM channel uses it as an independent check on the
model's own context labels (disagreements become conflicts, never silent overrides).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime

from doc2fhir_contracts import Certainty, Experiencer, Polarity

from doc2fhir_extract.pdf import PageText

_DATETIME_PATTERNS = (
    re.compile(r"(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})[ T](?P<H>\d{1,2}):(?P<M>\d{2})"),
    re.compile(r"(?P<m>\d{1,2})/(?P<d>\d{1,2})/(?P<y>\d{4})\s+(?P<H>\d{1,2}):(?P<M>\d{2})"),
)
_DATE_PATTERNS = (
    re.compile(r"(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})"),
    re.compile(r"(?P<m>\d{1,2})/(?P<d>\d{1,2})/(?P<y>\d{4})"),
)

_NEG_PRE = re.compile(
    r"\b(no evidence of|negative for|ruled out|rule out|r/o|no signs of|no|not|denies|denied|without|"
    r"free of)\b",
    re.I,
)
_NEG_POST = re.compile(r"\b(ruled out|was excluded|excluded|not present)\b", re.I)
_SUSPECT_PRE = re.compile(r"\b(possible|probable|suspected|suspect|concern for|likely|rule out|r/o)\b", re.I)
_TERMINATOR = re.compile(r"\b(but|however|although|except)\b", re.I)
_FAMILY = re.compile(
    r"\b(family history|fhx|fh:|mother|father|sister|brother|grandmother|grandfather|aunt|uncle)\b", re.I
)
_HISTORY = re.compile(r"\b(history of|h/o|hx of|past medical history|pmh|prior|baseline)\b", re.I)
_DIAGNOSIS_YEAR = re.compile(r"^\s*(?:in\s+|\(\s*)(?:19|20)\d{2}\b(?![-/])", re.I)

# "rule out" / "r/o" express uncertainty, not negation.
_UNCERTAIN_NOT_NEGATION = {"rule out", "r/o"}

# Sentence separators: ';', or a '.' that is not a decimal point (a decimal point has a digit on both sides,
# so "at 23:00." still ends a sentence while "4.6" does not).
_SENT_SEP = re.compile(r";|\.(?!\d)|(?<!\d)\.")


@dataclass(frozen=True)
class Line:
    start: int
    end: int
    text: str


def lines(page: PageText) -> list[Line]:
    return [Line(m.start(), m.end(), m.group(0)) for m in re.finditer(r"[^\r\n]+", page.text)]


def line_at(page: PageText, pos: int) -> Line | None:
    for ln in lines(page):
        if ln.start <= pos < ln.end:
            return ln
    return None


def sentence_bounds_in_line(line: Line, pos_in_line: int) -> tuple[int, int]:
    """Sentence containing pos_in_line within one line (offsets relative to the line)."""
    seps = [m.start() for m in _SENT_SEP.finditer(line.text)]
    left = max([s + 1 for s in seps if s < pos_in_line], default=0)
    right = min([s for s in seps if s >= pos_in_line], default=len(line.text))
    return left, right


def sentence_span(page: PageText, pos: int) -> tuple[int, int]:
    """Sentence containing `pos` across line breaks (absolute offsets). Line breaks don't end sentences,
    but a blank line does."""
    text = page.text
    seps = [m.start() for m in _SENT_SEP.finditer(text)] + [m.start() for m in re.finditer(r"\n\s*\n", text)]
    left = max([s + 1 for s in seps if s < pos], default=0)
    right = min([s for s in seps if s >= pos], default=len(text))
    return left, right


def sentence_spans(page: PageText) -> list[tuple[int, int]]:
    """All sentence spans (start, end) on the page in order.

    Blank lines end sentences; single line breaks do not.
    """
    text = page.text
    if not text:
        return []
    seps = sorted(
        [m.start() for m in _SENT_SEP.finditer(text)] + [m.start() for m in re.finditer(r"\n\s*\n", text)]
    )
    spans: list[tuple[int, int]] = []
    left = 0
    for sep in seps:
        if sep > left:
            spans.append((left, sep))
        left = sep + 1
    if left < len(text):
        spans.append((left, len(text)))
    return spans


def _valid_datetime(y: int, mo: int, d: int, h: int, mi: int) -> str | None:
    try:
        dt = datetime(y, mo, d, h, mi)
    except ValueError:
        return None
    return dt.strftime("%Y-%m-%dT%H:%M:00")


def _valid_date(y: int, mo: int, d: int) -> str | None:
    try:
        dt = date(y, mo, d)
    except ValueError:
        return None
    return dt.strftime("%Y-%m-%d")


def find_datetime(text: str) -> str | None:
    for pat in _DATETIME_PATTERNS:
        for m in pat.finditer(text):
            iso = _valid_datetime(int(m["y"]), int(m["m"]), int(m["d"]), int(m["H"]), int(m["M"]))
            if iso is not None:
                return iso
    return None


def to_iso_date(text: str) -> str | None:
    for pat in _DATE_PATTERNS:
        for m in pat.finditer(text):
            iso = _valid_date(int(m["y"]), int(m["m"]), int(m["d"]))
            if iso is not None:
                return iso
    return None


# --------------------------------------------------------------------------- partial date-times
# Forms that need a date or year from elsewhere on the page. Callers record where the date came from.

_DATETIME_NO_YEAR = re.compile(
    r"(?<![\d/])(?P<m>\d{1,2})/(?P<d>\d{1,2})(?![\d/])\s+(?P<H>\d{1,2}):(?P<M>\d{2})\b"
)
_TIME_ONLY = re.compile(r"(?:\bat\s+|^\s*)(?P<H>[01]?\d|2[0-3]):(?P<M>[0-5]\d)\b(?!\s*[ap]\.?m\b)", re.I)
_DOB_BEFORE = re.compile(r"\b(?:DOB|Date of Birth)\s*:?\s*$", re.I)


def page_date_in(text: str) -> str | None:
    """A full date (YYYY-MM-DD or MM/DD/YYYY) on this line that can date the lines below it.
    A date of birth is never a page date."""
    for pat in _DATE_PATTERNS:
        for m in pat.finditer(text):
            if not _DOB_BEFORE.search(text[: m.start()]):
                iso = _valid_date(int(m["y"]), int(m["m"]), int(m["d"]))
                if iso is not None:
                    return iso
    return None


def datetime_without_year(text: str, year: int) -> str | None:
    """'11/10 05:00' with the year supplied by the caller (from a full date earlier on the page)."""
    for m in _DATETIME_NO_YEAR.finditer(text):
        iso = _valid_datetime(year, int(m["m"]), int(m["d"]), int(m["H"]), int(m["M"]))
        if iso is not None:
            return iso
    return None


def time_only(text: str) -> str | None:
    """'at 23:00' or a row that starts with '04:44'. Returns 'HH:MM', or None when there is no time or more
    than one (which time belongs to the value is then unclear)."""
    found = {f"{int(m['H']):02d}:{int(m['M']):02d}" for m in _TIME_ONLY.finditer(text)}
    return found.pop() if len(found) == 1 else None


# --------------------------------------------------------------------------- measurement context

_WINDOW = 40  # characters before a label that can change its meaning
_TARGET_BEFORE = re.compile(
    r"\b(goal|target|titrat\w*\s+to|keep|maintain|threshold|exceeds?|above|below|less than|greater than)\b",
    re.I,
)
_TARGET_AFTER = re.compile(r"^\s*(or|and)\s+(more|higher|greater|less|lower|above|below)\b", re.I)
_HISTORICAL_BEFORE = re.compile(r"\b(baseline|prior|previous|last known|history of|h/o)\b", re.I)
# "(08/2026)", "in 08/2026", "(2019)", "in 2019" right after the value. Not an ISO date (2026-11-09).
_HISTORICAL_AFTER = re.compile(r"^\s*[(,]?\s*(?:in\s+)?(?:\d{1,2}/)?(?:19|20)\d{2}(?![-/\d])", re.I)


def measurement_context(page: PageText, start: int, end: int) -> str | None:
    """Reason a measurement at [start, end) is not a current result, or None.

    `historical_value`: a baseline or an earlier value ("Baseline creatinine 0.9 mg/dL (08/2026)").
    `target_or_threshold_mention`: a goal or limit ("goal MAP 65 or more", "keep SpO2 92 % or more").
    Looks only inside the mention's sentence and at most _WINDOW characters before the label.
    """
    sent_l, _ = sentence_span(page, start)
    before = page.text[max(sent_l, start - _WINDOW) : start]
    before = re.split(r"[,;()]", before)[-1]  # stay inside the list item: "(baseline ...), Bilirubin 2.1"
    after = page.text[end : end + 30]
    if _HISTORICAL_BEFORE.search(before) or _HISTORICAL_AFTER.search(after):
        return "historical_value"
    if _TARGET_BEFORE.search(before) or _TARGET_AFTER.search(after):
        return "target_or_threshold_mention"
    return None


_FILLER = {"a", "an", "the", "any", "and", "or", "of", "evidence", "signs", "sign", "symptoms", "for"}


def negated_qualifier(line: Line, pos_in_line: int) -> str | None:
    """Words that narrow a negated term within its list item, e.g. 'MRSA' in 'Ruled out: MRSA pneumonia'.

    Negating the narrower concept says nothing about the general one, so the caller must not record the
    general concept as refuted. Returns the qualifier text, or None when the term stands alone."""
    sent_l, _ = sentence_bounds_in_line(line, pos_in_line)
    before = line.text[sent_l:pos_in_line]
    cut = max((m.end() for m in re.finditer(r"[,:;]", before)), default=0)
    cut = max(
        [cut] + [m.end() for m in _NEG_PRE.finditer(before)] + [m.end() for m in _NEG_POST.finditer(before)]
    )
    words = [w for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9-]*", before[cut:]) if w.lower() not in _FILLER]
    return " ".join(words) or None


_SPECIMEN_QUALITY = re.compile(
    r"(?<!not )(?<!no )\b(hemolyz\w*|haemolys\w*|hemolysis|clotted|qns|quantity not sufficient|"
    r"contaminat\w*|interpret with caution)\b",
    re.I,
)


def specimen_quality_problem(text_after_value: str) -> str | None:
    """'specimen_quality:<word>' when the text after a result says the specimen was bad.
    A negated mention ('not hemolyzed') does not count."""
    m = _SPECIMEN_QUALITY.search(text_after_value)
    return f"specimen_quality:{m.group(1).lower()}" if m else None


def effective_time_at(page: PageText, pos: int) -> str | None:
    """Date-time on the line containing `pos`, else the last date-time stated on an earlier line."""
    last: str | None = None
    for ln in lines(page):
        dt = find_datetime(ln.text)
        if ln.start <= pos < ln.end:
            return dt or last
        if ln.start > pos:
            break
        if dt:
            last = dt
    return last


@dataclass(frozen=True)
class MentionContext:
    polarity: Polarity
    certainty: Certainty
    experiencer: Experiencer
    historical: bool


def detect_context(page: PageText, start: int, end: int) -> MentionContext:
    """ConText-style context for the mention at [start, end), looking within its sentence on its line."""
    line = line_at(page, start)
    if line is None:
        return MentionContext(Polarity.AFFIRMED, Certainty.CERTAIN, Experiencer.PATIENT, False)
    ls, le = start - line.start, min(end, line.end) - line.start
    sent_l, sent_r = sentence_bounds_in_line(line, ls)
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

    experiencer = Experiencer.FAMILY if _FAMILY.search(before) else Experiencer.PATIENT
    historical = bool(_HISTORY.search(before) or _DIAGNOSIS_YEAR.match(after))
    return MentionContext(polarity, certainty, experiencer, historical)
