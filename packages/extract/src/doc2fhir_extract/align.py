"""3-tier alignment merging raw OCR lines and pixel bboxes onto LLM semantic chunks.

Alignment tiers (in order):
- Method A (`exact`): Exact substring containment (score = 100.0).
- Method B (`fuzzy`): Fuzzy partial matching via rapidfuzz (`partial_ratio >= 50.0`).
- Method C (`proportional`): Proportional sequential reading-order mapping when OCR line text is empty.

Each semantic chunk then receives its enclosing pixel bounding box `[min_x1, min_y1, max_x2, max_y2]`.
Unmatched non-empty OCR lines are returned separately rather than silently dropped.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from rapidfuzz import fuzz

from doc2fhir_extract.ocr import OcrLine, PixelBBox

FUZZY_PARTIAL_THRESHOLD = 50.0
AlignmentMethod = Literal["exact", "fuzzy", "proportional"]


@dataclass(frozen=True)
class SemanticChunk:
    """One semantic text chunk produced by an LLM for a page."""

    chunk_id: str
    text: str
    page_number: int
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AlignedOcrLine:
    """An OCR line attached to a semantic chunk with its alignment method and score."""

    line: OcrLine
    method: AlignmentMethod
    score: float


@dataclass(frozen=True)
class AlignedSemanticChunk:
    """A semantic chunk paired with its merged OCR lines and enclosing pixel bbox."""

    chunk: SemanticChunk
    lines: list[AlignedOcrLine]
    enclosing_bbox: PixelBBox | None


@dataclass(frozen=True)
class PageAlignmentResult:
    """Result of aligning all OCR lines on a page to LLM semantic chunks."""

    chunks: list[AlignedSemanticChunk]
    unmatched_lines: list[OcrLine]


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def align_ocr_to_semantic_chunks(
    ocr_lines: Sequence[OcrLine],
    semantic_chunks: Sequence[SemanticChunk],
    *,
    fuzzy_threshold: float = FUZZY_PARTIAL_THRESHOLD,
) -> PageAlignmentResult:
    """Merge each raw OCR line + pixel bbox onto its matching LLM semantic chunk (3-tier fallback)."""
    m = len(semantic_chunks)
    if m == 0:
        return PageAlignmentResult(chunks=[], unmatched_lines=list(ocr_lines))

    norm_chunks = [_norm(c.text) for c in semantic_chunks]
    buckets: list[list[AlignedOcrLine]] = [[] for _ in range(m)]
    unmatched: list[OcrLine] = []
    n = len(ocr_lines)

    for idx, line in enumerate(ocr_lines):
        norm_line = _norm(line.text)

        # Method C: proportional sequential reading-order mapping if OCR line text is empty.
        if not norm_line:
            target = min(m - 1, (idx * m) // max(1, n))
            buckets[target].append(AlignedOcrLine(line=line, method="proportional", score=0.0))
            continue

        # Method A: exact substring containment (score = 100).
        exact_idx = next(
            (ci for ci, nc in enumerate(norm_chunks) if nc and (norm_line in nc or nc in norm_line)),
            None,
        )
        if exact_idx is not None:
            buckets[exact_idx].append(AlignedOcrLine(line=line, method="exact", score=100.0))
            continue

        # Method B: fuzzy partial matching via rapidfuzz (partial_ratio >= 50).
        best_idx: int | None = None
        best_score = -1.0
        for ci, nc in enumerate(norm_chunks):
            if not nc:
                continue
            score = float(fuzz.partial_ratio(norm_line, nc))
            if score > best_score:
                best_score = score
                best_idx = ci
        if best_idx is not None and best_score >= fuzzy_threshold:
            buckets[best_idx].append(AlignedOcrLine(line=line, method="fuzzy", score=round(best_score, 2)))
            continue

        unmatched.append(line)

    aligned_chunks = [
        AlignedSemanticChunk(
            chunk=chunk,
            lines=bucket,
            enclosing_bbox=PixelBBox.enclosing([a.line.bbox for a in bucket]),
        )
        for chunk, bucket in zip(semantic_chunks, buckets, strict=True)
    ]
    return PageAlignmentResult(chunks=aligned_chunks, unmatched_lines=unmatched)
