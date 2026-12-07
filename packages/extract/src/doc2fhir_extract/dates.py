"""Two-pass cross-page service date propagation for multi-page clinical documents.

Pass 1: Detect explicit ISO dates (YYYY-MM-DD, or MM/DD/YYYY normalized to ISO; never DOB)
        on anchored pages.
Pass 2: Propagate the most recent explicit date forward across unanchored intermediate pages
        (e.g. multi-page labs or flowsheets) until a new explicit date appears.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from doc2fhir_extract.context import lines, page_date_in
from doc2fhir_extract.pdf import PageText

DateSource = Literal["anchored", "propagated", "none"]


@dataclass(frozen=True)
class PageServiceDate:
    """Resolved service date for a 1-based page number."""

    page_number: int
    service_date: str | None  # ISO YYYY-MM-DD
    source: DateSource
    anchored_from_page: int | None = None


def _detect_page_anchor_date(page: PageText) -> str | None:
    """Return the first explicit non-DOB ISO date on `page`, or None if unanchored."""
    if not page.has_text_layer:
        return None
    for ln in lines(page):
        iso_date = page_date_in(ln.text)
        if iso_date is not None:
            return iso_date
    return None


def process_service_dates(pages: Sequence[PageText]) -> dict[int, PageServiceDate]:
    """Two-pass service date resolution across ordered pages.

    Pass 1 detects explicit ISO dates on anchored pages.
    Pass 2 propagates the active explicit date forward across unanchored intermediate pages
    until a new explicit date appears.
    """
    ordered = sorted(pages, key=lambda p: p.page_number)

    # Pass 1: detect explicit ISO dates on anchored pages.
    anchored: dict[int, str] = {}
    for page in ordered:
        found = _detect_page_anchor_date(page)
        if found is not None:
            anchored[page.page_number] = found

    # Pass 2: propagate forward across unanchored intermediate pages.
    resolved: dict[int, PageServiceDate] = {}
    active_date: str | None = None
    active_anchor_page: int | None = None
    for page in ordered:
        pn = page.page_number
        if pn in anchored:
            active_date = anchored[pn]
            active_anchor_page = pn
            resolved[pn] = PageServiceDate(
                page_number=pn,
                service_date=active_date,
                source="anchored",
                anchored_from_page=pn,
            )
        elif active_date is not None:
            resolved[pn] = PageServiceDate(
                page_number=pn,
                service_date=active_date,
                source="propagated",
                anchored_from_page=active_anchor_page,
            )
        else:
            resolved[pn] = PageServiceDate(
                page_number=pn,
                service_date=None,
                source="none",
                anchored_from_page=None,
            )
    return resolved
