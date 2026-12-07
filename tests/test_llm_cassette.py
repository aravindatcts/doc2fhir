"""Replay real MedGemma outputs recorded in spike S0 through LangExtract's resolver and our rules.

No model needed: the outputs are in tests/cassettes/s0_medgemma_outputs.json.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest
from doc2fhir_contracts import Finding, FindingStatus, GroundingStatus, Issue, ReconciliationStatus
from doc2fhir_extract import rules
from doc2fhir_extract.llm import ground_raw_extractions, raw_from_model_output
from doc2fhir_extract.pdf import load_pdf
from doc2fhir_extract.reconcile import reconcile_page

pytest.importorskip("langextract")

ROOT = Path(__file__).resolve().parents[1]
CASSETTE = ROOT / "tests" / "cassettes" / "s0_medgemma_outputs.json"


def _spike_documents() -> ModuleType:
    spec = importlib.util.spec_from_file_location("s0_documents", ROOT / "spikes/s0_langextract/documents.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses look up their module here
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def replay(tmp_path_factory: pytest.TempPathFactory) -> dict[str, tuple[list[Finding], list[Issue]]]:
    docs = _spike_documents()
    cassette = json.loads(CASSETTE.read_text())
    out_dir = tmp_path_factory.mktemp("s0")
    by_name = {d.name: d for d in docs.DOCUMENTS}
    results: dict[str, tuple[list[Finding], list[Issue]]] = {}
    for entry in cassette["pages"]:
        loaded = load_pdf(docs.build_pdf(by_name[entry["doc"]], out_dir))
        page = loaded.pages[entry["page"] - 1]
        raws = raw_from_model_output(page.text, entry["output"])
        llm_f, llm_i = ground_raw_extractions(document_id=loaded.source.document_id, page=page, raws=raws)
        rule_f, _ = rules.extract_page(document_id=loaded.source.document_id, page=page)
        results[f"{entry['doc']}:{entry['page']}"] = (reconcile_page(rule_f, llm_f), llm_i)
    return results


def _all(replay: dict[str, tuple[list[Finding], list[Issue]]]) -> list[Finding]:
    return [f for fs, _ in replay.values() for f in fs]


def test_every_accepted_llm_citation_is_exact_or_normalized(replay) -> None:  # type: ignore[no-untyped-def]
    for f in _all(replay):
        if f.status is FindingStatus.ACCEPTED:
            for c in f.citations:
                assert c.grounding_status in (GroundingStatus.EXACT, GroundingStatus.NORMALIZED)


def test_reworded_quotes_are_reviewed_not_rejected(replay) -> None:  # type: ignore[no-untyped-def]
    fs, issues = replay["s0_progress_note:1"]
    lac = [f for f in fs if "reworded_quote_words_in_one_sentence" in (f.status_reason or "")]
    assert any("Lactate improved from 4.6 to 2.1 mmol/L" in f.citations[0].quote for f in lac)
    assert all(f.status is FindingStatus.NEEDS_REVIEW for f in lac)
    assert not any("Lactate 2.1" in i.message for i in issues)


def test_rule_out_marked_negated_by_model_becomes_a_conflict(replay) -> None:  # type: ignore[no-untyped-def]
    fs, _ = replay["s0_progress_note:1"]
    (arf,) = [f for f in fs if f.label.lower() == "acute respiratory failure"]
    assert arf.status is FindingStatus.NEEDS_REVIEW
    assert arf.reconciliation_status is ReconciliationStatus.CONFLICT
    assert arf.status_reason and "polarity(rules=affirmed,llm=negated)" in arf.status_reason


def test_lab_report_is_confirmed_by_both_channels(replay) -> None:  # type: ignore[no-untyped-def]
    fs, issues = replay["s0_lab_report:1"]
    confirmed = {f.label for f in fs if f.reconciliation_status is ReconciliationStatus.CONFIRMED_BOTH}
    assert {"Lactate", "Creatinine", "Platelets", "Sodium", "Potassium", "Hemoglobin"} <= confirmed
    assert not [i for i in issues if i.code == "llm_ungrounded_rejected"]


def test_no_finding_without_a_citation(replay) -> None:  # type: ignore[no-untyped-def]
    for f in _all(replay):
        assert f.citations and all(c.quote for c in f.citations)


def test_unit_letters_are_not_read_as_a_concept_label(replay) -> None:  # type: ignore[no-untyped-def]
    # Real MedGemma output: "Urine output 0.3 mL/kg/hr". The "hr" of the unit used to pick heart rate.
    fs, _ = replay["s0_progress_note:1"]
    (uo,) = [f for f in fs if f.label.lower() == "urine output"]
    assert uo.code is None
    assert uo.status is FindingStatus.NEEDS_REVIEW
    assert uo.status_reason and "concept_not_in_catalog" in uo.status_reason
