"""Tests for PDF chunking and recursive size bisection."""

from __future__ import annotations

from pathlib import Path

import pypdfium2 as pdfium
from doc2fhir_extract.chunking import chunk_pdf
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas


def _build_n_page_pdf(path: Path, n_pages: int) -> Path:
    c = canvas.Canvas(str(path), pagesize=letter, invariant=1)
    for i in range(1, n_pages + 1):
        c.drawString(72, 720, f"Synthetic page {i} of {n_pages} - Lactate 2.1 mmol/L")
        c.showPage()
    c.save()
    return path


def test_chunk_pdf_splits_into_10_page_chunks_in_memory(tmp_path: Path) -> None:
    pdf = _build_n_page_pdf(tmp_path / "doc25.pdf", 25)
    chunks, issues = chunk_pdf(pdf, chunk_pages=10)
    assert not issues
    assert [(c.page_start, c.page_end) for c in chunks] == [(1, 10), (11, 20), (21, 25)]
    assert [c.chunk_index for c in chunks] == [0, 1, 2]

    # Each chunk holds valid in-memory PDF bytes with the exact expected page count.
    for ch in chunks:
        doc = pdfium.PdfDocument(ch.pdf_bytes)
        try:
            assert len(doc) == ch.page_count
        finally:
            doc.close()


def test_chunk_pdf_recursively_bisects_when_exceeding_max_bytes(tmp_path: Path) -> None:
    pdf = _build_n_page_pdf(tmp_path / "doc12.pdf", 12)
    base_chunks, _ = chunk_pdf(pdf, chunk_pages=10)
    ten_page_size = base_chunks[0].size_bytes

    # Pick a byte limit smaller than a 10-page chunk so it must recursively bisect.
    limit = max(1, int(ten_page_size * 0.65))
    chunks, _ = chunk_pdf(pdf, chunk_pages=10, max_chunk_bytes=limit)
    assert len(chunks) > 2

    # Pages remain contiguous, complete (1..12), and strictly ordered.
    covered = [p for c in chunks for p in range(c.page_start, c.page_end + 1)]
    assert covered == list(range(1, 13))
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))


def test_chunk_pdf_flags_single_page_exceeding_max_bytes(tmp_path: Path) -> None:
    pdf = _build_n_page_pdf(tmp_path / "doc2.pdf", 2)
    chunks, issues = chunk_pdf(pdf, chunk_pages=10, max_chunk_bytes=10)
    assert [(c.page_start, c.page_end) for c in chunks] == [(1, 1), (2, 2)]
    assert all(c.oversized_single_page for c in chunks)
    assert [i.code for i in issues] == ["chunk_exceeds_max_bytes", "chunk_exceeds_max_bytes"]
