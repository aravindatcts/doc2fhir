from __future__ import annotations

from pathlib import Path

from doc2fhir_extract.pdf import LoadedDocument, load_pdf

from tests.fixtures import build_rotated_pdf, build_sample_pdf


def test_source_document_identity(loaded: LoadedDocument, sample_pdf: Path) -> None:
    assert loaded.source.page_count == 3
    assert loaded.source.size_bytes == sample_pdf.stat().st_size
    assert len(loaded.source.document_id) == 64


def test_document_id_is_deterministic(tmp_path: Path) -> None:
    a = build_sample_pdf(tmp_path / "a.pdf")
    b = build_sample_pdf(tmp_path / "b.pdf")
    assert load_pdf(a).source.document_id == load_pdf(b).source.document_id


def test_word_offsets_match_page_text(loaded: LoadedDocument) -> None:
    for page in loaded.pages:
        for w in page.words:
            assert page.text[w.char_start : w.char_end] == w.text
            assert not any(ch.isspace() for ch in w.text)


def test_word_boxes_are_normalized_top_left(loaded: LoadedDocument) -> None:
    page = loaded.pages[0]
    assert page.words, "page 1 should have words"
    for w in page.words:
        b = w.bbox
        assert 0.0 <= b.x0 < b.x1 <= 1.0
        assert 0.0 <= b.y0 < b.y1 <= 1.0
    # First line is drawn near the top of the page; the footer near the bottom.
    first = page.words[0]
    footer = next(w for w in page.words if w.text == "SYNTHETIC")
    assert first.bbox.y0 < 0.15
    assert footer.bbox.y0 > 0.9


def test_words_on_a_line_run_left_to_right(loaded: LoadedDocument) -> None:
    page = loaded.pages[1]
    lactate = next(i for i, w in enumerate(page.words) if w.text == "Lactate")
    a, b = page.words[lactate], page.words[lactate + 1]
    assert b.bbox.x0 > a.bbox.x1
    assert abs(a.bbox.y0 - b.bbox.y0) < 0.01


def test_blank_page_is_flagged_not_silently_skipped(loaded: LoadedDocument) -> None:
    assert loaded.pages[2].has_text_layer is False
    flagged = [i for i in loaded.issues if i.code == "no_text_layer"]
    assert [i.page for i in flagged] == [3]


def test_rotated_page_boxes_follow_display_orientation(tmp_path: Path) -> None:
    doc = load_pdf(build_rotated_pdf(tmp_path / "rot.pdf"))
    page = doc.pages[0]
    assert page.rotation == 90
    assert page.width_pt > page.height_pt  # displayed landscape
    lactate = next(w for w in page.words if w.text == "Lactate")
    # A horizontal word on the unrotated page is vertical once the page is turned 90 degrees.
    assert (lactate.bbox.y1 - lactate.bbox.y0) > (lactate.bbox.x1 - lactate.bbox.x0)
    for w in page.words:
        assert 0.0 <= w.bbox.x0 <= w.bbox.x1 <= 1.0
        assert 0.0 <= w.bbox.y0 <= w.bbox.y1 <= 1.0
