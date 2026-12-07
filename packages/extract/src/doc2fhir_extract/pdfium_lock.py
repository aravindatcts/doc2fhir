"""One process-wide lock for every pypdfium2 call.

PDFium is not thread-safe: two threads may not call into it at the same time, not even on different
documents. Without this lock the concurrent chunk pipeline (async_pipeline.py) crashed the interpreter
(segfault / abort) on a 100-page PDF. Hold `PDFIUM_LOCK` around any code that opens, reads, renders or
closes a pypdfium2 object, and close pages/text pages/bitmaps explicitly while holding it, so that no
pdfium cleanup runs later from a garbage-collector finalizer on another thread.

It is re-entrant, so helpers that take it may call each other.
"""

from __future__ import annotations

import threading

PDFIUM_LOCK = threading.RLock()
