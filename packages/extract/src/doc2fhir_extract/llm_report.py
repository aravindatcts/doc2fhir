"""Human-readable progress lines describing what the LLM channel extracted on a page and what became of it.

Used for progress output only (stderr); findings.json and the issues are the record. Outcomes are the
final ones, after reconciliation with the rules channel (an LLM-only finding goes to review by default; one
the rules also found is merged into the rules finding).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence

from doc2fhir_contracts import (
    Certainty,
    Experiencer,
    Finding,
    FindingKind,
    FindingStatus,
    Issue,
    Polarity,
    ReconciliationStatus,
)

from doc2fhir_extract.llm import RawExtraction

REJECTION_CODES = {
    "llm_ungrounded_rejected": "not on the page",
    "llm_value_not_in_source": "value not on the page",
    "llm_unknown_class": "unknown class",
}
_RECON_LABEL = {
    ReconciliationStatus.CONFIRMED_BOTH: "rules agree",
    ReconciliationStatus.CONFLICT: "conflicts with rules",
    ReconciliationStatus.LLM_ONLY_GROUNDED: "LLM only",
}
_MARK = {FindingStatus.ACCEPTED: "+", FindingStatus.NEEDS_REVIEW: "?"}
QUOTE_WIDTH = 48


def _span_key(f: Finding) -> tuple[int, int, int] | None:
    c = next((c for c in f.citations if c.channel.value == "llm"), None)
    return (c.page, c.char_start, c.char_end) if c is not None else None


def final_outcomes(
    llm_findings: Sequence[Finding], merged: Sequence[Finding]
) -> list[tuple[Finding, Finding]]:
    """(LLM finding, the finding it ended up as after reconciliation), in page order."""
    by_span: dict[tuple[int, int, int], Finding] = {}
    for m in merged:
        key = _span_key(m)
        if key is not None:
            by_span.setdefault(key, m)
    out = []
    for f in sorted(llm_findings, key=lambda x: x.citations[0].char_start):
        key = _span_key(f)
        out.append((f, by_span.get(key, f) if key is not None else f))
    return out


def _reason_names(reason: str | None) -> list[str]:
    """'concept_not_in_catalog;unit_not_in_source:mg' -> ['concept_not_in_catalog', 'unit_not_in_source']."""
    return [re.split(r"[:(]", r, maxsplit=1)[0] for r in (reason or "").split(";") if r]


def _counts(counter: Counter[str], limit: int = 4) -> str:
    items = [f"{k} {v}" for k, v in counter.most_common(limit)]
    if len(counter) > limit:
        items.append(f"+{len(counter) - limit} more")
    return ", ".join(items)


def page_summary(
    raws: Sequence[RawExtraction],
    llm_findings: Sequence[Finding],
    llm_issues: Sequence[Issue],
    merged: Sequence[Finding],
) -> list[str]:
    """Two lines: what the model returned, and what became of it."""
    found = Counter(r.cls for r in raws)
    outcomes = final_outcomes(llm_findings, merged)
    status = Counter(final.status for _, final in outcomes)
    review = Counter(
        name
        for _, final in outcomes
        if final.status is FindingStatus.NEEDS_REVIEW
        for name in _reason_names(final.status_reason)
    )
    rejected = Counter(REJECTION_CODES[i.code] for i in llm_issues if i.code in REJECTION_CODES)
    recon = Counter(
        _RECON_LABEL[final.reconciliation_status]
        for _, final in outcomes
        if final.reconciliation_status in _RECON_LABEL
    )
    result = (
        f"  result: {len(llm_findings)} findings: {status[FindingStatus.ACCEPTED]} accepted, "
        f"{status[FindingStatus.NEEDS_REVIEW]} review"
    )
    if review:
        result += f" ({_counts(review)})"
    result += f"; {sum(rejected.values())} rejected"
    if rejected:
        result += f" ({_counts(rejected)})"
    if recon:
        result += f" | {_counts(recon)}"
    return [f"  found: {len(raws)} extractions" + (f" ({_counts(found, 5)})" if found else ""), result]


def _describe(f: Finding) -> str:
    if f.kind in (FindingKind.LAB, FindingKind.VITAL):
        unit = f.unit_ucum or f.unit or ""
        what = f"{f.label} = {f.value_text or '?'}{(' ' + unit) if unit else ''}"
    elif f.kind is FindingKind.DIAGNOSIS:
        context = [
            *(["negated"] if f.polarity is Polarity.NEGATED else []),
            *(["family"] if f.experiencer is Experiencer.FAMILY else []),
            *(["suspected"] if f.certainty is Certainty.SUSPECTED else []),
        ]
        what = f.label + (f" ({', '.join(context)})" if context else "")
    else:
        extra = {k: v for k, v in f.attributes.items() if k in ("dose", "route", "status")}
        what = f.label + (f" ({', '.join(f'{k} {v}' for k, v in extra.items())})" if extra else "")
    if f.code is not None:
        what += f" [{f.code.code}]"
    return what


def _quote(text: str) -> str:
    text = " ".join(text.split())
    return repr(text if len(text) <= QUOTE_WIDTH else text[: QUOTE_WIDTH - 3] + "...")


def finding_lines(
    llm_findings: Sequence[Finding], llm_issues: Sequence[Issue], merged: Sequence[Finding]
) -> list[str]:
    """One line per LLM finding (final outcome, what it says, why) and per rejected extraction."""
    lines = []
    for f, final in final_outcomes(llm_findings, merged):
        recon = _RECON_LABEL.get(final.reconciliation_status, "")
        why = f"  reason: {final.status_reason}" if final.status is FindingStatus.NEEDS_REVIEW else ""
        lines.append(
            f"    {_MARK.get(final.status, ' ')} {final.status.value:<12} {f.kind.value:<10} "
            f"{_quote(f.citations[0].quote):<{QUOTE_WIDTH + 2}} {_describe(f)}"
            + (f"  <{recon}>" if recon else "")
            + why
        )
    for i in llm_issues:
        if i.code in REJECTION_CODES:
            lines.append(f"    x rejected     {i.message}")
    return lines
