from __future__ import annotations

from doc2fhir_contracts import Channel, FindingStatus, GroundingStatus, ReconciliationStatus
from doc2fhir_extract import rules
from doc2fhir_extract.llm import RawExtraction, ground_raw_extractions
from doc2fhir_extract.pdf import LoadedDocument
from doc2fhir_extract.reconcile import reconcile_page


def _setup(loaded: LoadedDocument, page_idx: int, raws: list[RawExtraction]):  # type: ignore[no-untyped-def]
    page = loaded.pages[page_idx]
    doc_id = loaded.source.document_id
    rf, _ = rules.extract_page(document_id=doc_id, page=page)
    lf, _ = ground_raw_extractions(document_id=doc_id, page=page, raws=raws)
    return rf, lf


def _exact(loaded: LoadedDocument, page_idx: int, cls: str, text: str, **attrs: str) -> RawExtraction:
    s = loaded.pages[page_idx].text.index(text)
    return RawExtraction(cls, text, dict(attrs), "match_exact", s, s + len(text))


def test_confirmed_both_merges_citations(loaded: LoadedDocument) -> None:
    raw = _exact(loaded, 1, "lab", "Lactate 4.2 mmol/L", name="Lactate", value="4.2", unit="mmol/L")
    rf, lf = _setup(loaded, 1, [raw])
    out = reconcile_page(rf, lf)
    (lac,) = [f for f in out if f.label == "Lactate"]
    assert lac.reconciliation_status is ReconciliationStatus.CONFIRMED_BOTH
    assert [c.channel for c in lac.citations] == [Channel.RULES, Channel.LLM]
    assert lac.status is FindingStatus.ACCEPTED
    # nothing dropped: every rules finding is still there, the LLM one was merged
    assert len(out) == len(rf)


def test_rules_only_and_llm_only(loaded: LoadedDocument) -> None:
    raw = _exact(loaded, 0, "diagnosis", "Testpatient", polarity="affirmed")  # not a catalog concept
    rf, lf = _setup(loaded, 0, [raw])
    out = reconcile_page(rf, lf)
    statuses = {f.reconciliation_status for f in out}
    assert ReconciliationStatus.RULES_ONLY in statuses
    (llm_only,) = [f for f in out if f.reconciliation_status is ReconciliationStatus.LLM_ONLY_GROUNDED]
    assert llm_only.status is FindingStatus.NEEDS_REVIEW
    assert len(out) == len(rf) + len(lf)


def test_llm_only_policy(loaded: LoadedDocument) -> None:
    # "HR 118" is found by rules too, so use a fresh exact lab the rules can't see: none exist on the
    # sample, so drop the rules side to simulate an LLM-only accepted finding.
    raw = _exact(loaded, 1, "lab", "Lactate 4.2 mmol/L", name="Lactate", value="4.2", unit="mmol/L")
    _, lf = _setup(loaded, 1, [raw])
    (review,) = reconcile_page([], lf)
    assert review.status is FindingStatus.NEEDS_REVIEW and review.status_reason == "llm_only"
    (kept,) = reconcile_page([], lf, llm_only_policy="accept_if_exact")
    assert kept.status is FindingStatus.ACCEPTED


def test_value_conflict(loaded: LoadedDocument) -> None:
    rf, lf = _setup(
        loaded,
        1,
        [_exact(loaded, 1, "lab", "Lactate 4.2 mmol/L", name="Lactate", value="4.2", unit="mmol/L")],
    )
    lf = [f.model_copy(update={"value": 9.9, "value_text": "9.9"}) for f in lf]
    out = reconcile_page(rf, lf)
    (lac,) = [f for f in out if f.label == "Lactate"]
    assert lac.reconciliation_status is ReconciliationStatus.CONFLICT
    assert lac.status is FindingStatus.NEEDS_REVIEW
    assert lac.status_reason and "channel_conflict:value(rules=4.2,llm=9.9)" in lac.status_reason


def test_context_conflict(loaded: LoadedDocument) -> None:
    raw = _exact(loaded, 0, "diagnosis", "acute kidney injury", polarity="affirmed")
    rf, lf = _setup(loaded, 0, [raw])
    out = reconcile_page(rf, lf)
    (aki,) = [f for f in out if f.label.lower() == "acute kidney injury"]
    assert aki.reconciliation_status is ReconciliationStatus.CONFLICT
    assert aki.status is FindingStatus.NEEDS_REVIEW
    assert aki.status_reason and "polarity(rules=negated,llm=affirmed)" in aki.status_reason


def test_unit_conflict_is_flagged(loaded: LoadedDocument) -> None:
    raw = _exact(loaded, 1, "lab", "Lactate 4.2 mmol/L", name="Lactate", value="4.2", unit="mmol/L")
    rf, lf = _setup(loaded, 1, [raw])
    lf = [f.model_copy(update={"unit_ucum": "meq/L"}) for f in lf]
    out = reconcile_page(rf, lf)
    (lac,) = [f for f in out if f.label == "Lactate"]
    assert lac.reconciliation_status is ReconciliationStatus.CONFLICT
    assert lac.status is FindingStatus.NEEDS_REVIEW
    assert lac.status_reason and "channel_conflict:unit(rules=mmol/L,llm=meq/L)" in lac.status_reason


def test_fuzzy_llm_citation_is_not_merged_onto_accepted_rules_finding(loaded: LoadedDocument) -> None:
    # Reworded LLM quote overlaps the exact rules Lactate finding: accepted finding must keep only EXACT
    # citations, while the fuzzy LLM finding stays in review as LLM_ONLY_GROUNDED.
    raw = RawExtraction("lab", "4.2 mmol/L Lactate", {"name": "Lactate", "value": "4.2"}, "none")
    rf, lf = _setup(loaded, 1, [raw])
    out = reconcile_page(rf, lf)
    lacs = [f for f in out if f.label == "Lactate"]
    assert len(lacs) == 2
    accepted = [f for f in lacs if f.status is FindingStatus.ACCEPTED]
    review = [f for f in lacs if f.status is FindingStatus.NEEDS_REVIEW]
    assert len(accepted) == 1 and accepted[0].reconciliation_status is ReconciliationStatus.RULES_ONLY
    assert all(c.grounding_status is GroundingStatus.EXACT for c in accepted[0].citations)
    assert len(review) == 1 and review[0].reconciliation_status is ReconciliationStatus.LLM_ONLY_GROUNDED
    assert review[0].citations[0].grounding_status is GroundingStatus.FUZZY
