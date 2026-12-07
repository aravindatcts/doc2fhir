"""PDFium is not thread-safe: concurrent chunk OCR and PDF loading must not crash or change results.

Before the process-wide pypdfium2 lock, the async chunk pipeline segfaulted on a 100-page chart with the
default settings in 4 of 5 runs. The concurrent work runs in a subprocess so a crash fails this test
instead of killing the test session.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

PAGES = 60
LINES_PER_PAGE = 40

_SCRIPT = r"""
import asyncio, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from doc2fhir_extract.async_pipeline import process_pdf_chunks_async
from doc2fhir_extract.pdf import load_pdf

pdf = Path(sys.argv[1])

def ocr_sig(res):
    return [(p.page_number, [(ln.text, ln.bbox.to_list()) for ln in p.lines]) for p in res.ocr_pages]

serial = ocr_sig(asyncio.run(process_pdf_chunks_async(pdf, chunk_pages=2, max_concurrency=1)))
for _ in range(3):
    got = ocr_sig(asyncio.run(process_pdf_chunks_async(pdf, chunk_pages=2, max_concurrency=8)))
    assert got == serial, "concurrent OCR differs from serial OCR"

texts = [p.text for p in load_pdf(pdf).pages]
with ThreadPoolExecutor(max_workers=6) as pool:
    for loaded in pool.map(load_pdf, [pdf] * 6):
        assert [p.text for p in loaded.pages] == texts, "concurrent load_pdf differs"
print("OK", len(serial))
"""


def _build_long_pdf(path: Path) -> Path:
    c = canvas.Canvas(str(path), pagesize=letter)
    for p in range(1, PAGES + 1):
        y = 750
        for i in range(LINES_PER_PAGE):
            line = f"Page {p} line {i}: Lactate {p % 9}.{i % 10} mmol/L HR {60 + i} SpO2 9{i % 10} %"
            c.drawString(50, y, line)
            y -= 18
        c.drawString(50, 20, "SYNTHETIC TEST RECORD - NOT A MEDICAL RECORD")
        c.showPage()
    c.save()
    return path


def test_concurrent_chunk_ocr_and_load_pdf_do_not_crash(tmp_path: Path) -> None:
    pdf = _build_long_pdf(tmp_path / "long.pdf")
    proc = subprocess.run(
        [sys.executable, "-X", "faulthandler", "-c", _SCRIPT, str(pdf)],
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stderr[-3000:]}"
    assert proc.stdout.strip() == f"OK {PAGES}"
