"""Concurrent asyncio chunk pipeline: PDF chunking -> parallel OCR + LLM (with retries) -> alignment.

For each PDF chunk (default 10 pages, recursively bisected if > 10 MB):
1. Runs per-page OCR (pixel bounding boxes, saved locally when `work_dir` is set) and
   sends the same chunk concurrently to the LLM (retrying up to 5 times on failure).
2. Merges each raw OCR line + pixel bbox onto the corresponding LLM semantic chunk via
   the 3-tier fallback (`exact` -> `fuzzy >= 50` -> `proportional`) and computes each
   semantic chunk's enclosing pixel bounding box `[min_x1, min_y1, max_x2, max_y2]`.
"""

from __future__ import annotations

import asyncio
import inspect
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar, overload

from doc2fhir_contracts import Issue, Severity, Stage

from doc2fhir_extract.align import (
    FUZZY_PARTIAL_THRESHOLD,
    PageAlignmentResult,
    SemanticChunk,
    align_ocr_to_semantic_chunks,
)
from doc2fhir_extract.chunking import (
    DEFAULT_CHUNK_PAGES,
    DEFAULT_MAX_CHUNK_BYTES,
    PdfChunk,
    chunk_pdf,
)
from doc2fhir_extract.ocr import (
    DEFAULT_OCR_DPI,
    PageOcrCallable,
    PageOcrResult,
    default_ocr_page,
    ocr_pdf_chunk,
)

DEFAULT_MAX_LLM_RETRIES = 5
DEFAULT_MAX_CONCURRENCY = 4

T = TypeVar("T")

ChunkLLMCallable = Callable[[PdfChunk], list[SemanticChunk] | Awaitable[list[SemanticChunk]]]


@dataclass(frozen=True)
class ChunkProcessResult:
    """Outputs for a single processed PDF chunk."""

    chunk: PdfChunk
    ocr_pages: list[PageOcrResult]
    alignments: dict[int, PageAlignmentResult]  # page_number -> PageAlignmentResult
    llm_attempts: int = 0
    issues: list[Issue] = field(default_factory=list)


@dataclass(frozen=True)
class AsyncPipelineResult:
    """Aggregated ordered results across all chunks of a PDF."""

    chunks: list[ChunkProcessResult]
    ocr_pages: list[PageOcrResult]
    alignments: dict[int, PageAlignmentResult]
    issues: list[Issue]


@overload
async def run_with_retries(
    fn: Callable[[], Awaitable[T]],
    *,
    max_retries: int = DEFAULT_MAX_LLM_RETRIES,
    base_delay_s: float = 0.5,
) -> tuple[T, int]: ...


@overload
async def run_with_retries(
    fn: Callable[[], T],
    *,
    max_retries: int = DEFAULT_MAX_LLM_RETRIES,
    base_delay_s: float = 0.5,
) -> tuple[T, int]: ...


async def run_with_retries(
    fn: Callable[[], Any],
    *,
    max_retries: int = DEFAULT_MAX_LLM_RETRIES,
    base_delay_s: float = 0.5,
) -> tuple[Any, int]:
    """Execute a sync or async callable with up to `max_retries` retries after the initial attempt.

    Returns `(result, attempts_used)`. Raises the last exception if all attempts fail.
    """
    if max_retries < 0:
        raise ValueError("max_retries must be >= 0")

    last_exc: Exception | None = None
    total_attempts = max_retries + 1
    for attempt in range(1, total_attempts + 1):
        try:
            res = fn()
            if inspect.isawaitable(res):
                return await res, attempt
            return res, attempt
        except Exception as exc:  # noqa: BLE001 - retry transient LLM/network errors
            last_exc = exc
            if attempt < total_attempts and base_delay_s > 0:
                await asyncio.sleep(min(10.0, base_delay_s * (2 ** (attempt - 1))))
    if last_exc is None:
        raise RuntimeError("Retry loop exited without capturing an exception.")
    raise last_exc


def _serialize_alignment(chunk_res: ChunkProcessResult) -> dict[str, Any]:
    return {
        "chunk_index": chunk_res.chunk.chunk_index,
        "page_start": chunk_res.chunk.page_start,
        "page_end": chunk_res.chunk.page_end,
        "llm_attempts": chunk_res.llm_attempts,
        "pages": {
            str(page_num): {
                "chunks": [
                    {
                        "chunk_id": ac.chunk.chunk_id,
                        "text": ac.chunk.text,
                        "enclosing_bbox": ac.enclosing_bbox.to_list() if ac.enclosing_bbox else None,
                        "lines": [
                            {
                                "text": al.line.text,
                                "bbox": al.line.bbox.to_list(),
                                "method": al.method,
                                "score": al.score,
                            }
                            for al in ac.lines
                        ],
                    }
                    for ac in align_res.chunks
                ],
                "unmatched_lines": [ln.to_dict() for ln in align_res.unmatched_lines],
            }
            for page_num, align_res in sorted(chunk_res.alignments.items())
        },
    }


async def process_chunk_async(
    chunk: PdfChunk,
    *,
    ocr_fn: PageOcrCallable = default_ocr_page,
    llm_fn: ChunkLLMCallable | None = None,
    dpi: int = DEFAULT_OCR_DPI,
    work_dir: Path | None = None,
    max_llm_retries: int = DEFAULT_MAX_LLM_RETRIES,
    retry_delay_s: float = 0.5,
    fuzzy_threshold: float = FUZZY_PARTIAL_THRESHOLD,
    semaphore: asyncio.Semaphore | None = None,
) -> ChunkProcessResult:
    """Process one PDF chunk: run OCR and LLM concurrently, then align OCR bboxes to LLM chunks."""

    async def _run() -> ChunkProcessResult:
        issues: list[Issue] = []
        ocr_coro = asyncio.to_thread(ocr_pdf_chunk, chunk, ocr_fn=ocr_fn, dpi=dpi, work_dir=work_dir)

        if llm_fn is None:
            ocr_pages = await ocr_coro
            return ChunkProcessResult(chunk=chunk, ocr_pages=ocr_pages, alignments={}, llm_attempts=0)

        async def _invoke_llm() -> list[SemanticChunk]:
            res = llm_fn(chunk)
            if inspect.isawaitable(res):
                return await res
            return res

        async def _call_llm() -> tuple[list[SemanticChunk], int]:
            return await run_with_retries(
                _invoke_llm,
                max_retries=max_llm_retries,
                base_delay_s=retry_delay_s,
            )

        ocr_outcome, llm_outcome = await asyncio.gather(
            ocr_coro,
            _call_llm(),
            return_exceptions=True,
        )
        if isinstance(ocr_outcome, BaseException):
            raise ocr_outcome
        ocr_pages = ocr_outcome

        semantic_chunks: list[SemanticChunk] = []
        llm_attempts = 0
        if isinstance(llm_outcome, BaseException):
            llm_attempts = max_llm_retries + 1
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    stage=Stage.EXTRACT,
                    code="llm_failed_after_retries",
                    message=(
                        f"LLM failed on chunk {chunk.chunk_index} "
                        f"(pages {chunk.page_start}-{chunk.page_end}) after {max_llm_retries} retries "
                        f"({type(llm_outcome).__name__}: {str(llm_outcome)[:200]})."
                    ),
                    page=chunk.page_start,
                )
            )
        else:
            semantic_chunks, llm_attempts = llm_outcome

        by_page: dict[int, list[SemanticChunk]] = {}
        for sc in semantic_chunks:
            by_page.setdefault(sc.page_number, []).append(sc)

        alignments: dict[int, PageAlignmentResult] = {}
        for page_ocr in ocr_pages:
            alignments[page_ocr.page_number] = align_ocr_to_semantic_chunks(
                page_ocr.lines,
                by_page.get(page_ocr.page_number, []),
                fuzzy_threshold=fuzzy_threshold,
            )

        result = ChunkProcessResult(
            chunk=chunk,
            ocr_pages=ocr_pages,
            alignments=alignments,
            llm_attempts=llm_attempts,
            issues=issues,
        )
        if work_dir is not None:
            aligned_dir = Path(work_dir) / "aligned"
            aligned_dir.mkdir(parents=True, exist_ok=True)
            out_path = aligned_dir / f"chunk_{chunk.chunk_index:04d}.json"
            out_path.write_text(json.dumps(_serialize_alignment(result), indent=2) + "\n")
        return result

    if semaphore is None:
        return await _run()
    async with semaphore:
        return await _run()


async def process_pdf_chunks_async(
    path: Path,
    *,
    chunk_pages: int = DEFAULT_CHUNK_PAGES,
    max_chunk_bytes: int = DEFAULT_MAX_CHUNK_BYTES,
    ocr_fn: PageOcrCallable = default_ocr_page,
    llm_fn: ChunkLLMCallable | None = None,
    dpi: int = DEFAULT_OCR_DPI,
    work_dir: Path | None = None,
    max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
    max_llm_retries: int = DEFAULT_MAX_LLM_RETRIES,
    retry_delay_s: float = 0.5,
    fuzzy_threshold: float = FUZZY_PARTIAL_THRESHOLD,
) -> AsyncPipelineResult:
    """Chunk a PDF and process all chunks concurrently using asyncio."""
    chunks, chunk_issues = await asyncio.to_thread(
        chunk_pdf,
        path,
        chunk_pages=chunk_pages,
        max_chunk_bytes=max_chunk_bytes,
    )
    sem = asyncio.Semaphore(max(1, max_concurrency))
    chunk_results = list(
        await asyncio.gather(
            *(
                process_chunk_async(
                    chunk,
                    ocr_fn=ocr_fn,
                    llm_fn=llm_fn,
                    dpi=dpi,
                    work_dir=work_dir,
                    max_llm_retries=max_llm_retries,
                    retry_delay_s=retry_delay_s,
                    fuzzy_threshold=fuzzy_threshold,
                    semaphore=sem,
                )
                for chunk in chunks
            )
        )
    )
    chunk_results.sort(key=lambda r: r.chunk.chunk_index)

    all_ocr_pages: list[PageOcrResult] = []
    all_alignments: dict[int, PageAlignmentResult] = {}
    all_issues: list[Issue] = list(chunk_issues)
    for res in chunk_results:
        all_ocr_pages.extend(res.ocr_pages)
        all_alignments.update(res.alignments)
        all_issues.extend(res.issues)
    all_ocr_pages.sort(key=lambda p: p.page_number)

    return AsyncPipelineResult(
        chunks=chunk_results,
        ocr_pages=all_ocr_pages,
        alignments=all_alignments,
        issues=all_issues,
    )
