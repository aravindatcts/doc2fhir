"""Grounding: tie text back to exact positions in the source page.

Two uses:
1. `make_citation`: the rules channel already knows the character span; build the citation from it.
2. `ground_quote`: an LLM returns a quote; find it in the page text (exact -> normalized -> fuzzy).
   Anything not found is NOT_FOUND and must be rejected as a hallucination by the caller.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from doc2fhir_contracts import Channel, Citation, GroundingStatus
from rapidfuzz import fuzz

from doc2fhir_extract.pdf import PageText

FUZZY_CUTOFF = 90.0


@dataclass(frozen=True)
class GroundingResult:
    status: GroundingStatus
    start: int | None = None
    end: int | None = None
    score: float = 0.0
    occurrences: int = 0  # >1 means the quote is ambiguous on this page

    @property
    def found(self) -> bool:
        return self.status is not GroundingStatus.NOT_FOUND


def make_citation(
    *,
    document_id: str,
    page: PageText,
    start: int,
    end: int,
    channel: Channel,
    status: GroundingStatus = GroundingStatus.EXACT,
    score: float = 1.0,
) -> Citation:
    # Trim whitespace so the quote and boxes are tight.
    while start < end and page.text[start].isspace():
        start += 1
    while end > start and page.text[end - 1].isspace():
        end -= 1
    return Citation(
        document_id=document_id,
        page=page.page_number,
        char_start=start,
        char_end=end,
        quote=page.text[start:end],
        bboxes=page.boxes_for_span(start, end),
        channel=channel,
        grounding_status=status,
        grounding_score=round(score, 4),
    )


def _normalize_with_map(text: str) -> tuple[str, list[int]]:
    """Lower-case and collapse whitespace runs to one space; return the map normalized-index -> original."""
    out: list[str] = []
    index_map: list[int] = []
    prev_space = False
    for i, ch in enumerate(text):
        if ch.isspace():
            if prev_space:
                continue
            out.append(" ")
            index_map.append(i)
            prev_space = True
        else:
            out.append(ch.lower())
            index_map.append(i)
            prev_space = False
    return "".join(out), index_map


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip()).lower()


def _pick(starts: list[int], hint: int | None) -> int:
    if hint is None:
        return starts[0]
    return min(starts, key=lambda s: abs(s - hint))


def ground_quote(page: PageText, quote: str, *, hint_start: int | None = None) -> GroundingResult:
    quote = quote.strip()
    if not quote:
        return GroundingResult(GroundingStatus.NOT_FOUND)

    # 1. exact
    starts = [m.start() for m in re.finditer(re.escape(quote), page.text)]
    if starts:
        s = _pick(starts, hint_start)
        return GroundingResult(GroundingStatus.EXACT, s, s + len(quote), 1.0, len(starts))

    # 2. normalized (case + whitespace)
    norm_text, index_map = _normalize_with_map(page.text)
    nq = _norm(quote)
    nstarts = [m.start() for m in re.finditer(re.escape(nq), norm_text)]
    if nstarts:
        ns = _pick(nstarts, None)
        start = index_map[ns]
        end = index_map[ns + len(nq) - 1] + 1
        return GroundingResult(GroundingStatus.NORMALIZED, start, end, 1.0, len(nstarts))

    # 3. fuzzy (OCR noise, small wording differences). Never auto-accepted by callers.
    if len(nq) >= 4 and norm_text:
        al = fuzz.partial_ratio_alignment(nq, norm_text, score_cutoff=FUZZY_CUTOFF)
        if al is not None and al.dest_end > al.dest_start:
            start = index_map[al.dest_start]
            end = index_map[al.dest_end - 1] + 1
            return GroundingResult(GroundingStatus.FUZZY, start, end, al.score / 100.0, 1)

    return GroundingResult(GroundingStatus.NOT_FOUND)


def value_in_span(page: PageText, start: int, end: int, value_text: str) -> bool:
    """True if `value_text` appears in the span as a whole token (so '4.2' does not match '14.25')."""
    pattern = r"(?<![\d.])" + re.escape(value_text) + r"(?![\d])"
    return re.search(pattern, page.text[start:end]) is not None
