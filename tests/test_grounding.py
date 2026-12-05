from __future__ import annotations

from doc2fhir_contracts import BBox, Channel, GroundingStatus
from doc2fhir_extract.grounding import ground_quote, make_citation, value_in_span
from doc2fhir_extract.pdf import LoadedDocument, PageText, Word

DOC_ID = "0" * 64


def _page(text: str) -> PageText:
    words = []
    for i, tok in enumerate(text.split(" ")):
        start = sum(len(t) + 1 for t in text.split(" ")[:i])
        words.append(Word(tok, start, start + len(tok), BBox(x0=0.1 * i % 1, y0=0.1, x1=0.1 * i % 1, y1=0.2)))
    return PageText(1, 612, 792, 0, text, words)


def test_exact_match() -> None:
    page = _page("Assessment: Septic shock secondary to pneumonia.")
    r = ground_quote(page, "Septic shock")
    assert r.status is GroundingStatus.EXACT
    assert page.text[r.start : r.end] == "Septic shock"


def test_normalized_match_ignores_case_and_spacing() -> None:
    page = _page("Lactate   4.2 mmol/L")
    r = ground_quote(page, "lactate 4.2 MMOL/L")
    assert r.status is GroundingStatus.NORMALIZED
    assert page.text[r.start : r.end] == "Lactate   4.2 mmol/L"


def test_fuzzy_match_tolerates_ocr_noise() -> None:
    page = _page("Assessment: Septic shcck secondary to pneumonia.")
    r = ground_quote(page, "Septic shock secondary")
    assert r.status is GroundingStatus.FUZZY
    assert 0.9 <= r.score < 1.0


def test_hallucinated_quote_is_not_found() -> None:
    page = _page("Lactate 4.2 mmol/L. No evidence of acute kidney injury.")
    assert ground_quote(page, "meningitis").status is GroundingStatus.NOT_FOUND
    assert ground_quote(page, "").status is GroundingStatus.NOT_FOUND


def test_ambiguous_quote_reports_occurrences_and_uses_hint() -> None:
    page = _page("HR 118 then HR 96")
    r = ground_quote(page, "HR", hint_start=12)
    assert r.occurrences == 2
    assert r.start == 12


def test_value_in_span_is_token_exact() -> None:
    page = _page("Lactate 14.25 mmol/L and 4.2")
    assert not value_in_span(page, 0, 20, "4.2")
    assert value_in_span(page, 0, len(page.text), "4.2")
    assert value_in_span(page, 0, 20, "14.25")


def test_make_citation_trims_whitespace_and_collects_boxes(loaded: LoadedDocument) -> None:
    page = loaded.pages[1]
    start = page.text.index("Lactate")
    c = make_citation(
        document_id=loaded.source.document_id,
        page=page,
        start=start - 1 if page.text[start - 1].isspace() else start,
        end=start + len("Lactate 4.2 mmol/L") + 1,
        channel=Channel.RULES,
    )
    assert c.quote == "Lactate 4.2 mmol/L"
    assert len(c.bboxes) == 3
    assert c.page == 2
