"""PDF chunking: split a PDF into page chunks with recursive size bisection.

Each chunk holds valid in-memory PDF bytes for its 1-based page range. If a chunk exceeds
`max_chunk_bytes` (default 10 MB), its page range is recursively bisected in half until every
chunk fits (or a single page cannot be split further, which is flagged with a WARNING issue).
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

import pypdfium2 as pdfium
from doc2fhir_contracts import Issue, Severity, Stage

from doc2fhir_extract.pdfium_lock import PDFIUM_LOCK

DEFAULT_CHUNK_PAGES = 10
DEFAULT_MAX_CHUNK_BYTES = 10 * 1024 * 1024  # 10 MB


@dataclass(frozen=True)
class PdfChunk:
    """In-memory PDF slice for a contiguous 1-based page range [page_start, page_end]."""

    chunk_index: int
    page_start: int  # 1-based inclusive
    page_end: int  # 1-based inclusive
    pdf_bytes: bytes
    oversized_single_page: bool = False

    @property
    def page_count(self) -> int:
        return self.page_end - self.page_start + 1

    @property
    def size_bytes(self) -> int:
        return len(self.pdf_bytes)


def extract_page_range_bytes(src_doc: pdfium.PdfDocument, start_idx: int, end_idx: int) -> bytes:
    """Return valid in-memory PDF bytes for 0-based page indices [start_idx, end_idx)."""
    with PDFIUM_LOCK:
        dst = pdfium.PdfDocument.new()
        try:
            dst.import_pages(src_doc, pages=list(range(start_idx, end_idx)))
            buf = io.BytesIO()
            dst.save(buf)
            return buf.getvalue()
        finally:
            dst.close()


def chunk_pdf(
    path: Path,
    *,
    chunk_pages: int = DEFAULT_CHUNK_PAGES,
    max_chunk_bytes: int = DEFAULT_MAX_CHUNK_BYTES,
) -> tuple[list[PdfChunk], list[Issue]]:
    """Split `path` into `chunk_pages`-page in-memory PDF chunks, bisecting any > `max_chunk_bytes`."""
    if chunk_pages < 1:
        raise ValueError("chunk_pages must be >= 1")
    if max_chunk_bytes < 1:
        raise ValueError("max_chunk_bytes must be >= 1")

    path = Path(path)
    issues: list[Issue] = []
    raw_chunks: list[tuple[int, int, bytes, bool]] = []

    def _split_range(src: pdfium.PdfDocument, start_idx: int, end_idx: int) -> None:
        data = extract_page_range_bytes(src, start_idx, end_idx)
        if len(data) > max_chunk_bytes and (end_idx - start_idx) > 1:
            mid = (start_idx + end_idx) // 2
            _split_range(src, start_idx, mid)
            _split_range(src, mid, end_idx)
            return
        oversized = len(data) > max_chunk_bytes
        if oversized:
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    stage=Stage.INGEST,
                    code="chunk_exceeds_max_bytes",
                    message=(
                        f"Single page {start_idx + 1} is {len(data)} bytes "
                        f"(exceeds max_chunk_bytes={max_chunk_bytes}); kept unsplit."
                    ),
                    page=start_idx + 1,
                )
            )
        raw_chunks.append((start_idx + 1, end_idx, data, oversized))

    with PDFIUM_LOCK:
        src = pdfium.PdfDocument(str(path))
        try:
            total = len(src)
            for start in range(0, total, chunk_pages):
                _split_range(src, start, min(start + chunk_pages, total))
        finally:
            src.close()

    chunks = [
        PdfChunk(
            chunk_index=idx,
            page_start=ps,
            page_end=pe,
            pdf_bytes=data,
            oversized_single_page=oversized,
        )
        for idx, (ps, pe, data, oversized) in enumerate(raw_chunks)
    ]
    return chunks, issues
