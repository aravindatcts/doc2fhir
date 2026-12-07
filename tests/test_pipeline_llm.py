"""Pipeline with a fake LLM channel (no model), plus FHIR output for merged findings."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from doc2fhir_contracts import Channel, FindingsDocument, ReconciliationStatus
from doc2fhir_extract.llm import CallStat, LLMConfig, RawExtraction
from doc2fhir_extract.pipeline import extract_document
from doc2fhir_fhir import citations as cz
from doc2fhir_fhir.mapper import map_findings

from tests.conftest import FIXED_TIME


class FakeLLM:
    """Returns an exact 'Lactate 4.2 mmol/L' extraction on the page that has it."""

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0
        self.unloaded = False

    def __call__(self, page_text: str) -> list[RawExtraction]:
        self.calls += 1
        if self.fail:
            raise TimeoutError("model timed out")
        q = "Lactate 4.2 mmol/L"
        if q not in page_text:
            return []
        s = page_text.index(q)
        attrs = {"name": "Lactate", "value": "4.2", "unit": "mmol/L"}
        return [RawExtraction("lab", q, attrs, "match_exact", s, s + len(q))]

    def unload(self) -> None:
        self.unloaded = True


def _run(pdf: Path, llm: FakeLLM, **cfg: Any) -> FindingsDocument:
    return extract_document(pdf, extracted_at=FIXED_TIME, llm=llm, llm_config=LLMConfig(**cfg))


def test_llm_channel_merges_and_unloads(sample_pdf: Path) -> None:
    llm = FakeLLM()
    doc = _run(sample_pdf, llm)
    assert llm.calls == 2  # text pages only; the blank page is skipped
    assert llm.unloaded
    assert doc.extractor.channels == [Channel.RULES, Channel.LLM]
    assert doc.extractor.llm_model == "medgemma2:e4b"
    lac = next(f for f in doc.findings if f.label == "Lactate")
    assert lac.reconciliation_status is ReconciliationStatus.CONFIRMED_BOTH
    assert sum(1 for i in doc.issues if i.code == "llm_page_stats") == 2


def test_llm_failure_keeps_rules_result(sample_pdf: Path, findings_doc: FindingsDocument) -> None:
    doc = _run(sample_pdf, FakeLLM(fail=True))
    assert [i.code for i in doc.issues if i.code == "llm_failed"] == ["llm_failed", "llm_failed"]
    assert {f.finding_id for f in doc.findings} == {f.finding_id for f in findings_doc.findings}


def test_skip_pages_covered_by_rules(sample_pdf: Path) -> None:
    llm = FakeLLM()
    doc = _run(sample_pdf, llm, skip_pages_covered=0.0)
    assert llm.calls == 0
    assert sum(1 for i in doc.issues if i.code == "llm_skipped_page_covered_by_rules") == 2


def test_keep_loaded(sample_pdf: Path) -> None:
    llm = FakeLLM()
    _run(sample_pdf, llm, unload_after=False)
    assert not llm.unloaded


def test_merged_finding_carries_both_citations_in_fhir(sample_pdf: Path) -> None:
    doc = _run(sample_pdf, FakeLLM())
    lac = next(f for f in doc.findings if f.label == "Lactate")
    res = {f"{e.resource['resourceType']}/{e.resource['id']}": e.resource for e in map_findings(doc).entries}
    obs = res[f"Observation/d2f-{lac.finding_id}"]
    tags = {(t["system"], t["code"]) for t in obs["meta"]["tag"]}
    assert (cz.TAG_CHANNEL, "rules") in tags and (cz.TAG_CHANNEL, "llm") in tags
    assert (cz.TAG_RECONCILIATION, "confirmed_both") in tags
    cites = [e for e in obs["extension"] if e["url"] == cz.EXT_CITATION]
    assert len(cites) == 2


# --------------------------------------------------------------------------- progress messages


def test_progress_reports_each_stage_of_an_llm_run(sample_pdf: Path) -> None:
    messages: list[str] = []
    extract_document(sample_pdf, extracted_at=FIXED_TIME, llm=FakeLLM(), progress=messages.append)
    text = "\n".join(messages)
    assert messages[0] == f"reading {sample_pdf.name}"
    assert "3 pages (1 without a text layer" in text
    assert "page 2/3: rules " in text and "running LLM on" in text
    assert "page 2/3: LLM done in" in text and "1 extractions, 1 kept, 0 rejected" in text
    assert "page 3/3: no text layer, skipped" in text
    assert "unloading" in text
    assert messages[-1].startswith("extraction done in")


def test_progress_reports_skipped_and_failed_pages(sample_pdf: Path) -> None:
    messages: list[str] = []
    cfg = LLMConfig(skip_pages_covered=0.0)
    extract_document(sample_pdf, llm=FakeLLM(), llm_config=cfg, progress=messages.append)
    assert any("LLM skipped (rules cover" in m for m in messages)

    messages.clear()
    extract_document(sample_pdf, llm=FakeLLM(fail=True), progress=messages.append)
    assert any("LLM failed after" in m and "TimeoutError" in m for m in messages)


def test_rules_only_run_reports_without_per_page_noise(sample_pdf: Path) -> None:
    messages: list[str] = []
    extract_document(sample_pdf, progress=messages.append)
    assert not any(m.startswith("page ") for m in messages)
    assert messages[-1].startswith("extraction done in")


def test_library_prints_nothing_without_a_progress_callback(sample_pdf: Path, capsys: Any) -> None:
    doc = extract_document(sample_pdf, llm=FakeLLM())
    from doc2fhir_fhir.loader import convert_and_load

    convert_and_load(doc, client=None)
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""


# --------------------------------------------------------------------------- output cap, unparseable replies


def test_output_cap_reaches_the_ollama_request() -> None:
    import pytest

    pytest.importorskip("langextract")
    from doc2fhir_extract.llm import LangExtractRunner

    model = LangExtractRunner(LLMConfig(max_output_tokens=1234))._build()  # no request is sent
    assert model._extra_kwargs["max_output_tokens"] == 1234
    assert LLMConfig().max_output_tokens + 2000 <= LLMConfig().num_ctx  # leaves room for the prompt


class TruncatingLLM:
    """Like the real runner when one reply per page is cut off: LangExtract returns nothing for that call,
    and the runner records it as not parsed."""

    def __init__(self) -> None:
        self.calls: list[CallStat] = []

    def __call__(self, page_text: str) -> list[RawExtraction]:
        self.calls += [CallStat(1.0, 100, True), CallStat(270.0, 24000, False)]
        return []


def test_unparseable_llm_reply_is_reported_not_silently_lost(sample_pdf: Path) -> None:
    doc = extract_document(sample_pdf, extracted_at=FIXED_TIME, llm=TruncatingLLM())
    flagged = [i for i in doc.issues if i.code == "llm_output_not_parsed"]
    assert [i.page for i in flagged] == [1, 2]  # both text pages; page 3 has no text layer
    assert all(i.severity.value == "warning" and "1 of 2 LLM calls" in i.message for i in flagged)
    clean = extract_document(sample_pdf, extracted_at=FIXED_TIME, llm=FakeLLM())
    assert not [i for i in clean.issues if i.code == "llm_output_not_parsed"]


def test_progress_describes_llm_extractions_and_verbose_lists_each(sample_pdf: Path) -> None:
    messages: list[str] = []
    extract_document(sample_pdf, llm=FakeLLM(), progress=messages.append)
    assert "  found: 1 extractions (lab 1)" in messages
    assert any(
        m.startswith("  result: 1 findings: 1 accepted, 0 review; 0 rejected | rules agree 1")
        for m in messages
    )
    assert not any(m.startswith("    + ") for m in messages)

    messages.clear()
    extract_document(sample_pdf, llm=FakeLLM(), progress=messages.append, verbose=True)
    (line,) = [m for m in messages if m.startswith("    + ")]
    assert "'Lactate 4.2 mmol/L'" in line and "<rules agree>" in line
