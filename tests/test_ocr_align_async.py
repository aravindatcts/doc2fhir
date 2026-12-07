"""Tests for OCR pixel bboxes, 3-tier OCR-to-LLM alignment, and asyncio concurrent chunk processing."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from doc2fhir_extract.align import SemanticChunk, align_ocr_to_semantic_chunks
from doc2fhir_extract.async_pipeline import process_pdf_chunks_async, run_with_retries
from doc2fhir_extract.chunking import PdfChunk
from doc2fhir_extract.ocr import OcrLine, PixelBBox, parse_ocr_box


def test_parse_ocr_box_handles_polygon_and_flat_and_enclosing() -> None:
    poly = parse_ocr_box([[10.2, 20.6], [100.4, 20.1], [100.8, 45.2], [10.0, 45.9]])
    assert poly == PixelBBox(10, 20, 101, 46)

    flat = parse_ocr_box([50, 10, 200, 60])
    assert flat == PixelBBox(50, 10, 200, 60)

    enc = PixelBBox.enclosing([poly, flat])
    assert enc == PixelBBox(10, 10, 200, 60)
    assert enc.to_list() == [10, 10, 200, 60]

    norm = enc.to_normalized(1000, 1000)
    assert (norm.x0, norm.y0, norm.x1, norm.y1) == (0.01, 0.01, 0.2, 0.06)


def test_three_tier_alignment_and_enclosing_bbox() -> None:
    chunks = [
        SemanticChunk("c1", "Patient: Testpatient, Charlie. Lactate 4.2 mmol/L.", page_number=1),
        SemanticChunk("c2", "Assessment: Septic shock due to pneumonia.", page_number=1),
    ]
    ocr_lines = [
        # Method A: exact substring containment -> c1
        OcrLine("Lactate 4.2 mmol/L", PixelBBox(100, 200, 300, 220)),
        # Method B: fuzzy partial match (OCR typo) -> c2
        OcrLine("Sept1c sh0ck due to pneumon1a", PixelBBox(120, 400, 450, 430)),
        # Method C: empty OCR line text -> proportional sequential mapping (idx 2 of 4 -> c2)
        OcrLine("   ", PixelBBox(110, 435, 480, 460)),
        # Unmatched non-empty line -> preserved in unmatched_lines
        OcrLine("ZZZ-999-UNRELATED-HEADER", PixelBBox(10, 10, 80, 25)),
    ]

    res = align_ocr_to_semantic_chunks(ocr_lines, chunks)
    c1, c2 = res.chunks

    assert len(c1.lines) == 1
    assert c1.lines[0].method == "exact" and c1.lines[0].score == 100.0
    assert c1.enclosing_bbox == PixelBBox(100, 200, 300, 220)

    assert [a.method for a in c2.lines] == ["fuzzy", "proportional"]
    assert c2.lines[0].score >= 50.0
    # Enclosing bbox merges [120, 400, 450, 430] and [110, 435, 480, 460]
    assert c2.enclosing_bbox == PixelBBox(110, 400, 480, 460)

    assert [u.text for u in res.unmatched_lines] == ["ZZZ-999-UNRELATED-HEADER"]


def test_run_with_retries_succeeds_on_fifth_retry_and_raises_after_exhaustion() -> None:
    attempts = 0

    async def flaky_then_ok() -> str:
        nonlocal attempts
        attempts += 1
        if attempts <= 5:
            raise RuntimeError(f"transient {attempts}")
        return "ok"

    val, used = asyncio.run(run_with_retries(flaky_then_ok, max_retries=5, base_delay_s=0.0))
    assert val == "ok" and used == 6

    always_calls = 0

    async def always_fail() -> str:
        nonlocal always_calls
        always_calls += 1
        raise TimeoutError("down")

    with pytest.raises(TimeoutError):
        asyncio.run(run_with_retries(always_fail, max_retries=5, base_delay_s=0.0))
    assert always_calls == 6  # 1 initial + 5 retries


def test_process_pdf_chunks_async_runs_concurrently_and_persists_local_files(
    sample_pdf: Path, tmp_path: Path
) -> None:
    work_dir = tmp_path / "work"
    seen_chunks: list[int] = []
    flaky_attempts: dict[int, int] = {}

    async def fake_llm(chunk: PdfChunk) -> list[SemanticChunk]:
        seen_chunks.append(chunk.chunk_index)
        flaky_attempts[chunk.chunk_index] = flaky_attempts.get(chunk.chunk_index, 0) + 1
        # Simulate transient failure on first attempt of chunk 0, then succeed on retry.
        if chunk.chunk_index == 0 and flaky_attempts[0] == 1:
            raise RuntimeError("temporary LLM error")
        # Simulate total failure on chunk 2 (page 3) to verify graceful fallback after 5 retries.
        if chunk.chunk_index == 2:
            raise TimeoutError("persistent LLM outage")
        return [
            SemanticChunk(
                chunk_id=f"sc-{chunk.page_start}",
                text="Lactate 4.2 mmol/L" if chunk.page_start == 2 else "Septic shock",
                page_number=chunk.page_start,
            )
        ]

    res = asyncio.run(
        process_pdf_chunks_async(
            sample_pdf,
            chunk_pages=1,
            llm_fn=fake_llm,
            work_dir=work_dir,
            max_concurrency=3,
            max_llm_retries=5,
            retry_delay_s=0.0,
        )
    )

    assert len(res.chunks) == 3
    assert [p.page_number for p in res.ocr_pages] == [1, 2, 3]
    assert res.chunks[0].llm_attempts == 2  # succeeded on retry #1
    assert res.chunks[2].llm_attempts == 6  # 1 initial + 5 retries
    assert any(i.code == "llm_failed_after_retries" and i.page == 3 for i in res.issues)

    # Local OCR, chunk PDF, and aligned JSON files were persisted.
    assert (work_dir / "chunks" / "chunk_0000.pdf").exists()
    assert (work_dir / "ocr" / "page_0002.json").exists()
    assert (work_dir / "aligned" / "chunk_0001.json").exists()

    aligned_p2 = json.loads((work_dir / "aligned" / "chunk_0001.json").read_text())
    p2_chunks = aligned_p2["pages"]["2"]["chunks"]
    assert len(p2_chunks) == 1
    assert p2_chunks[0]["enclosing_bbox"] is not None
    assert len(p2_chunks[0]["enclosing_bbox"]) == 4
