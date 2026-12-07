"""Procedures: procedure-note headings (rules), LLM grounding, reconciliation and FHIR mapping.

Synthetic text only."""

from __future__ import annotations

from doc2fhir_contracts import Finding, FindingKind, FindingsDocument, FindingStatus, ReconciliationStatus
from doc2fhir_extract import rules
from doc2fhir_extract.llm import RawExtraction, ground_raw_extractions
from doc2fhir_extract.pdf import PageText
from doc2fhir_extract.reconcile import reconcile_page
from doc2fhir_fhir.mapper import map_findings

DOC = "d" * 64

NOTES = """PROCEDURE NOTES
Central venous catheter - 11/09/2026 07:45
Right internal jugular vein, ultrasound-guided. No complications.
Foley catheter - 11/09/2026 06:40 (ED)
16 Fr, placed by RN D. Sample.
Pericardial window - 11/09/2026 12:00
Done in the OR.
"""

NOTE = """PROGRESS NOTE 11/10/2026 08:00
An arterial line was placed at 08:20 for pressure monitoring. Bronchoscopy is planned for tomorrow.
"""


def _page(text: str, n: int = 1) -> PageText:
    return PageText(page_number=n, width_pt=612.0, height_pt=792.0, rotation=0, text=text)


def _procedures(text: str) -> list[Finding]:
    found, _ = rules.extract_page(document_id=DOC, page=_page(text), ctx=rules.PageContext())
    return [f for f in found if f.kind is FindingKind.PROCEDURE]


def _raw(page: PageText, text: str, **attrs: str) -> RawExtraction:
    start = page.text.index(text)
    return RawExtraction("procedure", text, dict(attrs), "match_exact", start, start + len(text))


def test_procedure_note_headings_are_performed_procedures_with_their_stated_time() -> None:
    got = [
        (f.label, f.code.code if f.code else None, f.effective_time, f.status.value, f.status_reason)
        for f in _procedures(NOTES)
    ]
    assert got == [
        ("Central venous catheter", "233527006", "2026-11-09T07:45:00", "accepted", None),
        ("Foley catheter", "410024004", "2026-11-09T06:40:00", "accepted", None),
        ("Pericardial window", None, "2026-11-09T12:00:00", "needs_review", "concept_not_in_catalog"),
    ]
    cvc = _procedures(NOTES)[0]
    assert cvc.citations[0].quote == "Central venous catheter - 11/09/2026 07:45"
    assert cvc.attributes["status"] == "performed" and cvc.attributes["effective_time_source"] == "stated"


def test_headings_count_only_on_a_procedure_notes_page() -> None:
    assert _procedures(NOTES.replace("PROCEDURE NOTES\n", "")) == []


def test_llm_procedure_needs_its_status_in_the_sentence() -> None:
    page = _page(NOTE)
    placed = _raw(page, "arterial line was placed", status="performed")
    planned = _raw(page, "Bronchoscopy is planned", status="planned")
    claimed = _raw(page, "Bronchoscopy is planned", status="performed")
    found, issues = ground_raw_extractions(document_id=DOC, page=page, raws=[placed, planned])
    assert not issues
    a, p = found
    (c,), _ = ground_raw_extractions(document_id=DOC, page=page, raws=[claimed])
    assert a.status is FindingStatus.ACCEPTED and a.code is not None and a.code.code == "392247006"
    assert a.label == "arterial line"
    assert p.status_reason == "procedure_not_performed:planned"
    # the model says performed, the sentence says planned: never accepted as done
    assert c.status_reason == "status_not_in_source:performed"


def test_rules_and_llm_disagreeing_on_a_procedure_status_is_a_conflict() -> None:
    page = _page(NOTES)
    rule = _procedures(NOTES)[0]
    llm, _ = ground_raw_extractions(
        document_id=DOC, page=page, raws=[_raw(page, "Central venous catheter", status="planned")]
    )
    (merged,) = reconcile_page([rule], llm)
    assert merged.reconciliation_status is ReconciliationStatus.CONFLICT
    assert "status(rules=performed,llm=planned)" in (merged.status_reason or "")


def test_performed_procedures_become_procedure_resources(findings_doc: FindingsDocument) -> None:
    cvc, foley, _ = _procedures(NOTES)
    planned = cvc.model_copy(update={"finding_id": "p" * 24, "attributes": {"status": "planned"}})
    result = map_findings(findings_doc.model_copy(update={"findings": [cvc, foley, planned]}))
    procs = {e.finding_id: e.resource for e in result.entries if e.resource["resourceType"] == "Procedure"}
    res = procs[cvc.finding_id]
    assert res["status"] == "completed"
    assert res["code"]["coding"][0] == {
        "system": "http://snomed.info/sct",
        "code": "233527006",
        "display": "Central venous cannula insertion",
    }
    assert res["code"]["text"] == "Central venous catheter"
    assert res["performedDateTime"] == "2026-11-09"  # date only; the stated time is in the extension
    assert any(x["url"].endswith("evidence-citation") for x in res["extension"])
    assert any(x["url"].endswith("stated-effective-time") for x in res["extension"])
    provenance_targets = {
        t["reference"]
        for e in result.entries
        if e.resource["resourceType"] == "Provenance"
        for t in e.resource["target"]
    }
    assert f"Procedure/{res['id']}" in provenance_targets
    skipped = {o.finding_id: o.reason for o in result.skipped}
    assert skipped[planned.finding_id] == "procedure_not_performed:planned"
