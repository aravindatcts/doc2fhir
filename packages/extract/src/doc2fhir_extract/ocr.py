"""Per-page OCR with absolute pixel bounding boxes and local JSON persistence.

Supports pluggable OCR engines (e.g. RapidOCR on rendered page images) and falls back
cleanly to native PDF text-layer coordinates scaled to pixel space when a page already
has a text layer and no external OCR engine is supplied.
"""

from __future__ import annotations

import importlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
from doc2fhir_contracts import BBox

from doc2fhir_extract.chunking import PdfChunk
from doc2fhir_extract.pdf import read_page
from doc2fhir_extract.pdfium_lock import PDFIUM_LOCK

DEFAULT_OCR_DPI = 150


@dataclass(frozen=True)
class PixelBBox:
    """Absolute pixel bounding box [x1, y1, x2, y2] with top-left origin."""

    x1: int
    y1: int
    x2: int
    y2: int

    def to_list(self) -> list[int]:
        return [self.x1, self.y1, self.x2, self.y2]

    def to_normalized(self, width_px: int, height_px: int) -> BBox:
        if width_px <= 0 or height_px <= 0:
            raise ValueError("Page pixel dimensions must be > 0")

        def _clamp(v: float) -> float:
            return min(1.0, max(0.0, v))

        x0 = _clamp(self.x1 / width_px)
        y0 = _clamp(self.y1 / height_px)
        x1 = _clamp(max(self.x1, self.x2) / width_px)
        y1 = _clamp(max(self.y1, self.y2) / height_px)
        return BBox(x0=x0, y0=y0, x1=x1, y1=y1)

    @classmethod
    def enclosing(cls, boxes: Sequence[PixelBBox]) -> PixelBBox | None:
        """Compute enclosing bounding box [min_x1, min_y1, max_x2, max_y2]."""
        if not boxes:
            return None
        return cls(
            x1=min(b.x1 for b in boxes),
            y1=min(b.y1 for b in boxes),
            x2=max(b.x2 for b in boxes),
            y2=max(b.y2 for b in boxes),
        )


def parse_ocr_box(raw_box: Sequence[Any]) -> PixelBBox:
    """Parse either a 4-point polygon [[x,y], ...] or flat [x1, y1, x2, y2] into a PixelBBox."""
    if len(raw_box) == 4 and all(isinstance(v, (int, float)) for v in raw_box):
        x1, y1, x2, y2 = (int(round(float(v))) for v in raw_box)
        return PixelBBox(min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))
    if len(raw_box) >= 2 and all(isinstance(pt, Sequence) and len(pt) >= 2 for pt in raw_box):
        xs = [int(round(float(pt[0]))) for pt in raw_box]
        ys = [int(round(float(pt[1]))) for pt in raw_box]
        return PixelBBox(min(xs), min(ys), max(xs), max(ys))
    raise ValueError(f"Unsupported OCR box format: {raw_box!r}")


@dataclass(frozen=True)
class OcrLine:
    """One raw OCR line with its absolute pixel bounding box."""

    text: str
    bbox: PixelBBox
    confidence: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "bbox": self.bbox.to_list(),
            "confidence": round(self.confidence, 4),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OcrLine:
        return cls(
            text=str(data["text"]),
            bbox=parse_ocr_box(data["bbox"]),
            confidence=float(data.get("confidence", 1.0)),
        )


@dataclass(frozen=True)
class PageOcrResult:
    """Per-page OCR output with pixel dimensions and ordered raw lines."""

    page_number: int  # 1-based
    width_px: int
    height_px: int
    lines: list[OcrLine]

    @property
    def full_text(self) -> str:
        return "\n".join(line.text for line in self.lines if line.text)

    def to_dict(self) -> dict[str, Any]:
        return {
            "page_number": self.page_number,
            "width_px": self.width_px,
            "height_px": self.height_px,
            "lines": [line.to_dict() for line in self.lines],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PageOcrResult:
        return cls(
            page_number=int(data["page_number"]),
            width_px=int(data["width_px"]),
            height_px=int(data["height_px"]),
            lines=[OcrLine.from_dict(item) for item in data.get("lines", [])],
        )


# Callable(pdf_page, page_number, dpi) -> PageOcrResult
PageOcrCallable = Callable[[Any, int, int], PageOcrResult]


def _ocr_from_text_layer(pdf_page: Any, page_number: int, dpi: int) -> PageOcrResult:
    """Extract line-level pixel bounding boxes from a PDF page's native text layer."""
    page_text = read_page(pdf_page, page_number, [])
    scale = dpi / 72.0
    width_px = max(1, int(round(page_text.width_pt * scale)))
    height_px = max(1, int(round(page_text.height_pt * scale)))

    lines: list[OcrLine] = []
    pos = 0
    for raw_line in page_text.text.splitlines(keepends=True):
        line_start = pos
        line_end = pos + len(raw_line)
        pos = line_end
        stripped = raw_line.strip()
        if not stripped:
            continue
        word_boxes = page_text.boxes_for_span(line_start, line_end)
        if word_boxes:
            bbox = PixelBBox(
                x1=int(round(min(b.x0 for b in word_boxes) * width_px)),
                y1=int(round(min(b.y0 for b in word_boxes) * height_px)),
                x2=int(round(max(b.x1 for b in word_boxes) * width_px)),
                y2=int(round(max(b.y1 for b in word_boxes) * height_px)),
            )
        else:
            bbox = PixelBBox(0, 0, width_px, height_px)
        lines.append(OcrLine(text=stripped, bbox=bbox, confidence=1.0))

    return PageOcrResult(page_number=page_number, width_px=width_px, height_px=height_px, lines=lines)


def _rapidocr_page(pdf_page: Any, page_number: int, dpi: int, ocr_engine: Any) -> PageOcrResult:
    """Render a PDF page to pixels and run a RapidOCR-compatible callable."""
    scale = dpi / 72.0
    bitmap = pdf_page.render(scale=scale)
    try:
        pil_image = bitmap.to_pil()
        width_px, height_px = pil_image.size
        result, _ = ocr_engine(pil_image)
    finally:
        bitmap.close()

    lines: list[OcrLine] = []
    for item in result or []:
        raw_box, text, score = item[0], str(item[1]), float(item[2])
        lines.append(OcrLine(text=text, bbox=parse_ocr_box(raw_box), confidence=score))
    return PageOcrResult(page_number=page_number, width_px=width_px, height_px=height_px, lines=lines)


def default_ocr_page(pdf_page: Any, page_number: int, dpi: int = DEFAULT_OCR_DPI) -> PageOcrResult:
    """Default per-page OCR: uses RapidOCR if installed on image-only pages, else native text layer."""
    native = _ocr_from_text_layer(pdf_page, page_number, dpi)
    if native.lines:
        return native
    try:
        rapidocr_mod = importlib.import_module("rapidocr_onnxruntime")
    except ImportError:
        return native
    return _rapidocr_page(pdf_page, page_number, dpi, rapidocr_mod.RapidOCR())


def ocr_pdf_chunk(
    chunk: PdfChunk,
    *,
    ocr_fn: PageOcrCallable = default_ocr_page,
    dpi: int = DEFAULT_OCR_DPI,
    work_dir: Path | None = None,
) -> list[PageOcrResult]:
    """Run OCR on every page of an in-memory PdfChunk and optionally save local JSON files."""
    ocr_dir: Path | None = None
    if work_dir is not None:
        ocr_dir = Path(work_dir) / "ocr"
        ocr_dir.mkdir(parents=True, exist_ok=True)
        chunk_pdf_path = Path(work_dir) / "chunks" / f"chunk_{chunk.chunk_index:04d}.pdf"
        chunk_pdf_path.parent.mkdir(parents=True, exist_ok=True)
        chunk_pdf_path.write_bytes(chunk.pdf_bytes)

    results: list[PageOcrResult] = []
    # `ocr_fn` reads or renders the pdfium page, so it runs under the lock (pdfium is not thread-safe);
    # OCR is therefore serialized across chunks, while the chunks' LLM calls still overlap.
    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(chunk.pdf_bytes)
        try:
            for offset in range(len(doc)):
                pdf_page = doc[offset]
                try:
                    results.append(ocr_fn(pdf_page, chunk.page_start + offset, dpi))
                finally:
                    pdf_page.close()
        finally:
            doc.close()
    if ocr_dir is not None:
        for page_res in results:
            out_path = ocr_dir / f"page_{page_res.page_number:04d}.json"
            out_path.write_text(json.dumps(page_res.to_dict(), indent=2) + "\n", encoding="utf-8")
    return results
