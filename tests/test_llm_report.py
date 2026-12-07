"""Progress lines describing what the LLM channel extracted (no model needed)."""

from __future__ import annotations

from doc2fhir_extract import rules
from doc2fhir_extract.llm import CallStat, RawExtraction, call_line, count_classes, ground_raw_extractions
from doc2fhir_extract.llm_report import finding_lines, page_summary
from doc2fhir_extract.pdf import LoadedDocument
from doc2fhir_extract.reconcile import reconcile_page

LAB_PAGE = 1


def _exact(text: str, page_text: str, cls: str, **attrs: str) -> RawExtraction:
    s = page_text.index(text)
    return RawExtraction(cls, text, dict(attrs), "match_exact", s, s + len(text))


def test_call_line_counts_extractions_by_class() -> None:
    parsed = [{"lab": "Lactate 4.2", "lab_attributes": {}}, {"vital": "HR 118"}, {"lab": "WBC 18.4"}]
    stat = CallStat(83.0, 4323, True, count_classes(parsed))
    assert (
        call_line(3, stat) == "  LLM call 3: 1 min 23 s, 3 extractions (lab 2, vital 1), 4323 characters out"
    )
    lost = call_line(4, CallStat(270.0, 15161, False))
    assert "NOT valid extraction JSON" in lost and "extractions" not in lost
    assert count_classes("not a list") == {}


def test_page_summary_and_finding_lines(loaded: LoadedDocument) -> None:
    page = loaded.pages[LAB_PAGE]
    raws = [
        _exact("Lactate 4.2 mmol/L", page.text, "lab", name="Lactate", value="4.2", unit="mmol/L"),
        _exact("Glucose 142", page.text, "lab", name="Glucose", value="142"),
        RawExtraction("medication", "meropenem 1 g IV", {}, "match_fuzzy", 0, 5),
    ]
    llm_f, llm_i = ground_raw_extractions(document_id=loaded.source.document_id, page=page, raws=raws)
    rule_f, _ = rules.extract_page(document_id=loaded.source.document_id, page=page)
    merged = reconcile_page(rule_f, llm_f)

    found, result = page_summary(raws, llm_f, llm_i, merged)
    assert found == "  found: 3 extractions (lab 2, medication 1)"
    assert result == (
        "  result: 2 findings: 1 accepted, 1 review (unit_missing 1); "
        "1 rejected (not on the page 1) | rules agree 2"
    )

    lines = finding_lines(llm_f, llm_i, merged)
    assert len(lines) == 3
    assert lines[0].startswith("    + accepted     lab") and "'Lactate 4.2 mmol/L'" in lines[0]
    assert "Lactate = 4.2 mmol/L [2524-7]" in lines[0] and lines[0].endswith("<rules agree>")
    assert lines[1].startswith("    ? needs_review lab") and lines[1].endswith("reason: unit_missing")
    assert lines[2].startswith("    x rejected") and "meropenem" in lines[2]


def test_finding_lines_show_the_page_concept_when_the_model_mislabels_it(loaded: LoadedDocument) -> None:
    page = loaded.pages[LAB_PAGE]
    raws = [_exact("Platelets 96", page.text, "vital", name="Heart rate", value="96")]
    llm_f, llm_i = ground_raw_extractions(document_id=loaded.source.document_id, page=page, raws=raws)
    (line,) = finding_lines(llm_f, llm_i, llm_f)
    assert " lab " in line and "Platelets = 96" in line
    assert "reason: concept_disagreement:llm=Heart rate,text=Platelets" in line
