"""Compare the rules channel with the LLM channel on one page.

- Both found it and agree: `confirmed_both`. One finding with both citations; status from the rules finding.
- Both found it, value or context differs: `conflict`. One finding with both citations, needs_review,
  and the reason names the difference.
- Only the LLM found it (grounded): `llm_only_grounded`. needs_review by default (policy "review"); with
  policy "accept_if_exact" an accepted LLM finding stays accepted.
- Only the rules found it: `rules_only`. Unchanged.
- LLM output not on the page: reported as an issue by the LLM channel, never a finding.

Nothing is dropped: every input finding ends up in the output, merged or not.
"""

from __future__ import annotations

from doc2fhir_contracts import Finding, FindingKind, FindingStatus, GroundingStatus, ReconciliationStatus

MEASUREMENT_KINDS = {FindingKind.LAB, FindingKind.VITAL}
# A MAR status word -> the LLM statuses that say the same thing (prompts/clinical_extraction.txt).
MAR_TO_LLM_STATUS: dict[str, set[str]] = {
    "given": {"given"},
    "started": {"given"},
    "rate change": {"given", "continued"},
    "held": {"held", "not_given"},
    "discontinued": {"discontinued"},
    "stopped": {"discontinued"},
    "due": {"ordered", "planned"},
    "not given": {"not_given"},
    "refused": {"not_given"},
}


def _span(f: Finding) -> tuple[int, int, int]:
    c = f.citations[0]
    return c.page, c.char_start, c.char_end


def _overlap(a: Finding, b: Finding) -> bool:
    pa, sa, ea = _span(a)
    pb, sb, eb = _span(b)
    return pa == pb and sa < eb and sb < ea


def _same_concept(r: Finding, m: Finding) -> bool:
    if r.kind != m.kind:
        return False
    if r.code and m.code:
        return r.code.system == m.code.system and r.code.code == m.code.code
    return r.label.strip().lower() == m.label.strip().lower()


def _conflict(r: Finding, m: Finding) -> str | None:
    if r.kind in MEASUREMENT_KINDS:
        diffs = []
        if r.value is not None and m.value is not None and r.value != m.value:
            diffs.append(f"value(rules={r.value_text},llm={m.value_text})")
        if r.unit_ucum is not None and m.unit_ucum is not None and r.unit_ucum != m.unit_ucum:
            diffs.append(f"unit(rules={r.unit_ucum},llm={m.unit_ucum})")
        return ",".join(diffs) or None
    if r.kind is FindingKind.DIAGNOSIS:
        diffs = []
        for key, rv in (
            ("polarity", r.polarity.value),
            ("experiencer", r.experiencer.value),
            ("certainty", r.certainty.value),
        ):
            lv = m.attributes.get(key)
            if lv is not None and lv.lower() != rv:
                diffs.append(f"{key}(rules={rv},llm={lv.lower()})")
        return ",".join(diffs) or None
    if r.kind is FindingKind.MEDICATION:
        diffs = []
        if r.value is not None and m.value is not None and (r.value, r.unit_ucum) != (m.value, m.unit_ucum):
            diffs.append(f"dose(rules={r.value_text} {r.unit},llm={m.value_text} {m.unit})")
        mar, llm_status = r.attributes.get("mar_status", "").lower(), m.attributes.get("status", "").lower()
        if mar and llm_status and llm_status not in MAR_TO_LLM_STATUS.get(mar, {mar}):
            diffs.append(f"status(rules={mar},llm={llm_status})")
        return ",".join(diffs) or None
    if r.kind is FindingKind.PROCEDURE:
        rs, ls = r.attributes.get("status", "").lower(), m.attributes.get("status", "").lower()
        return f"status(rules={rs},llm={ls})" if rs and ls and rs != ls else None
    return None


def _append_reason(existing: str | None, new: str) -> str:
    return f"{existing};{new}" if existing else new


def _has_fuzzy_citation(f: Finding) -> bool:
    return any(c.grounding_status is GroundingStatus.FUZZY for c in f.citations)


def reconcile_page(
    rules_findings: list[Finding], llm_findings: list[Finding], *, llm_only_policy: str = "review"
) -> list[Finding]:
    out: list[Finding] = []
    used_llm: set[str] = set()

    for r in rules_findings:
        match = next(
            (
                m
                for m in llm_findings
                if m.finding_id not in used_llm and _same_concept(r, m) and _overlap(r, m)
            ),
            None,
        )
        if match is None:
            out.append(r.model_copy(update={"reconciliation_status": ReconciliationStatus.RULES_ONLY}))
            continue
        conflict = _conflict(r, match)
        # A fuzzy/reworded LLM citation must never be attached to an ACCEPTED finding as CONFIRMED_BOTH:
        # keep conflicts merged for review, otherwise leave the exact rules finding accepted and the fuzzy
        # LLM finding in review as LLM_ONLY_GROUNDED.
        if conflict is None and r.status is FindingStatus.ACCEPTED and _has_fuzzy_citation(match):
            out.append(r.model_copy(update={"reconciliation_status": ReconciliationStatus.RULES_ONLY}))
            continue
        used_llm.add(match.finding_id)
        merged = {
            "citations": [*r.citations, *match.citations],
            "attributes": {**match.attributes, **r.attributes},
        }
        if conflict:
            merged.update(
                reconciliation_status=ReconciliationStatus.CONFLICT,
                status=FindingStatus.NEEDS_REVIEW,
                status_reason=_append_reason(r.status_reason, f"channel_conflict:{conflict}"),
            )
        else:
            merged.update(reconciliation_status=ReconciliationStatus.CONFIRMED_BOTH)
        out.append(r.model_copy(update=merged))

    for m in llm_findings:
        if m.finding_id in used_llm:
            continue
        update: dict[str, object] = {"reconciliation_status": ReconciliationStatus.LLM_ONLY_GROUNDED}
        if m.status is FindingStatus.ACCEPTED and llm_only_policy != "accept_if_exact":
            update.update(
                status=FindingStatus.NEEDS_REVIEW, status_reason=_append_reason(m.status_reason, "llm_only")
            )
        out.append(m.model_copy(update=update))

    out.sort(key=_span)
    return out
