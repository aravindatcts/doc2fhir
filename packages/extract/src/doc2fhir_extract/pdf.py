"""Read a PDF into per-page text with word boxes, using pypdfium2 (Apache-2.0 / BSD).

Each page becomes a PageText:
- `text`: the page's text layer, as pdfium returns it (lines separated by "\\r\\n").
- `words`: every run of non-whitespace characters with its character offsets into `text` and its box,
  normalized to [0, 1] with the origin at the top-left of the page as displayed (rotation applied).

Character offsets are the backbone of citations: a finding cites (page, char_start, char_end), and the
word boxes for that span come from `PageText.boxes_for_span`.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

import pypdfium2 as pdfium
from doc2fhir_contracts import BBox, Issue, Severity, SourceDocument, Stage

from doc2fhir_extract.pdfium_lock import PDFIUM_LOCK

# Pages with fewer non-whitespace characters than this are treated as having no usable text layer.
MIN_TEXT_CHARS = 20


@dataclass(frozen=True)
class Word:
    text: str
    char_start: int
    char_end: int
    bbox: BBox


@dataclass
class PageText:
    page_number: int  # 1-based
    width_pt: float
    height_pt: float
    rotation: int
    text: str
    words: list[Word] = field(default_factory=list)
    has_text_layer: bool = True

    def boxes_for_span(self, start: int, end: int) -> list[BBox]:
        """Boxes of every word that overlaps the character span [start, end)."""
        return [w.bbox for w in self.words if w.char_start < end and w.char_end > start]


@dataclass
class LoadedDocument:
    source: SourceDocument
    pages: list[PageText]
    issues: list[Issue]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _clamp(v: float) -> float:
    return min(1.0, max(0.0, v))


def _rotate_normalized(u: float, v: float, rotation: int) -> tuple[float, float]:
    """Map a top-left-origin normalized point on the unrotated page to the page as displayed.

    PDF /Rotate is clockwise. For 90 degrees, the unrotated left edge becomes the displayed top edge.
    """
    if rotation == 90:
        return 1.0 - v, u
    if rotation == 180:
        return 1.0 - u, 1.0 - v
    if rotation == 270:
        return v, 1.0 - u
    return u, v


def _normalize_box(
    left: float, bottom: float, right: float, top: float, width: float, height: float, rotation: int
) -> BBox:
    # PDF user space: origin bottom-left. Convert to top-left origin, then apply display rotation.
    u0, v0 = left / width, (height - top) / height
    u1, v1 = right / width, (height - bottom) / height
    (a0, b0), (a1, b1) = _rotate_normalized(u0, v0, rotation), _rotate_normalized(u1, v1, rotation)
    return BBox(
        x0=_clamp(min(a0, a1)),
        y0=_clamp(min(b0, b1)),
        x1=_clamp(max(a0, a1)),
        y1=_clamp(max(b0, b1)),
    )


def _read_page(page: pdfium.PdfPage, page_number: int, issues: list[Issue]) -> PageText:
    rotation = int(page.get_rotation() or 0) % 360
    disp_w, disp_h = page.get_size()
    # get_size() reports the displayed size; char boxes are in unrotated user space.
    width, height = (disp_h, disp_w) if rotation in (90, 270) else (disp_w, disp_h)

    textpage = page.get_textpage()
    try:
        n = textpage.count_chars()
        text = textpage.get_text_range(0, n) if n > 0 else ""
        one_to_one = len(text) == n
        if not one_to_one:
            # Surrogate pairs or generated characters break the 1:1 mapping; rebuild char by char.
            text = "".join(textpage.get_text_range(i, 1) or " " for i in range(n))
            issues.append(
                Issue(
                    severity=Severity.INFO,
                    stage=Stage.INGEST,
                    code="text_rebuilt_per_char",
                    message="Text length did not match character count; rebuilt per character.",
                    page=page_number,
                )
            )

        words: list[Word] = []
        i = 0
        while i < len(text):
            if text[i].isspace():
                i += 1
                continue
            j = i
            boxes: list[tuple[float, float, float, float]] = []
            while j < len(text) and not text[j].isspace():
                left, bottom, right, top = textpage.get_charbox(j, loose=True)
                if right > left and top > bottom:
                    boxes.append((left, bottom, right, top))
                j += 1
            if boxes:
                bbox = _normalize_box(
                    min(b[0] for b in boxes),
                    min(b[1] for b in boxes),
                    max(b[2] for b in boxes),
                    max(b[3] for b in boxes),
                    width,
                    height,
                    rotation,
                )
                words.append(Word(text=text[i:j], char_start=i, char_end=j, bbox=bbox))
            i = j
    finally:
        textpage.close()

    non_ws = sum(1 for ch in text if not ch.isspace())
    has_text = non_ws >= MIN_TEXT_CHARS
    if not has_text:
        issues.append(
            Issue(
                severity=Severity.WARNING,
                stage=Stage.OCR,
                code="no_text_layer",
                message=(
                    "Page has no usable text layer (likely scanned). OCR is not implemented yet, "
                    "so nothing was extracted from this page."
                ),
                page=page_number,
            )
        )
    return PageText(
        page_number=page_number,
        width_pt=float(disp_w),
        height_pt=float(disp_h),
        rotation=rotation,
        text=text,
        words=words,
        has_text_layer=has_text,
    )


def load_pdf(path: Path) -> LoadedDocument:
    path = Path(path)
    issues: list[Issue] = []
    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(str(path))
        try:
            pages = []
            for i in range(len(doc)):
                pdf_page = doc[i]
                try:
                    pages.append(_read_page(pdf_page, i + 1, issues))
                finally:
                    pdf_page.close()
        finally:
            doc.close()
    source = SourceDocument(
        document_id=sha256_file(path),
        filename=path.name,
        page_count=len(pages),
        size_bytes=path.stat().st_size,
    )
    return LoadedDocument(source=source, pages=pages, issues=issues)
