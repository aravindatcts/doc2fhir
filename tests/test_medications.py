"""Medications: MAR rows (rules), LLM grounding of narrative mentions, reconciliation and FHIR mapping.

Synthetic text only."""

from __future__ import annotations

from typing import Any

from doc2fhir_contracts import Finding, FindingKind, FindingsDocument, FindingStatus, ReconciliationStatus
from doc2fhir_extract import rules
from doc2fhir_extract.llm import RawExtraction, ground_raw_extractions
from doc2fhir_extract.pdf import PageText
from doc2fhir_extract.reconcile import reconcile_page
from doc2fhir_fhir.mapper import map_findings

DOC = "d" * 64
NOT_GIVEN = "medication_not_administered:"

MAR = """MEDICATION ADMINISTRATION RECORD - 11/09/2026
Time Medication Dose Route Status By Comment
------------------------------------------------
06:10 Vancomycin 1750 mg IV Given RN D. Sample loading dose, ED
06:30 Norepinephrine infusion 0.05 mcg/kg/min IV Started RN D. Sample MAP 58
07:30 Norepinephrine infusion 0.10 mcg/kg/min IV Rate change RN E. Example
09:10 Lisinopril 20 mg PO HELD RN E. Example AKI
10:30 Vancomycin - IV Discontinued Dr. B. Example MRSA PCR negative
21:00 Heparin 5000 units SQ Given RN F. Placeholder
21:30 Unobtainium 5 mg IV Given RN F. Placeholder
"""

NOTE = """PROGRESS NOTE 11/09/2026 08:00
Vancomycin 1750 mg IV was given in the ED. Ceftriaxone 2 g IV is ordered for tomorrow.
"""


def _page(text: str, n: int = 1) -> PageText:
    return PageText(page_number=n, width_pt=612.0, height_pt=792.0, rotation=0, text=text)


def _mar_findings() -> list[Finding]:
    found, _ = rules.extract_page(document_id=DOC, page=_page(MAR), ctx=rules.PageContext())
    return [f for f in found if f.kind is FindingKind.MEDICATION]


def _raw(page: PageText, text: str, **attrs: str) -> RawExtraction:
    start = page.text.index(text)
    return RawExtraction("medication", text, dict(attrs), "match_exact", start, start + len(text))


# --------------------------------------------------------------------------- rules: MAR rows


def test_mar_rows_only_administered_doses_are_accepted() -> None:
    meds = _mar_findings()
    got = [(f.label, f.value_text, f.unit, f.effective_time, f.status.value, f.status_reason) for f in meds]
    assert got == [
        ("Vancomycin", "1750", "mg", "2026-11-09T06:10:00", "accepted", None),
        ("Norepinephrine infusion", "0.05", "mcg/kg/min", "2026-11-09T06:30:00", "accepted", None),
        ("Norepinephrine infusion", "0.10", "mcg/kg/min", "2026-11-09T07:30:00", "accepted", None),
        ("Lisinopril", "20", "mg", "2026-11-09T09:10:00", "needs_review", NOT_GIVEN + "HELD"),
        ("Vancomycin", None, None, "2026-11-09T10:30:00", "needs_review", NOT_GIVEN + "Discontinued"),
        ("Heparin", "5000", "units", "2026-11-09T21:00:00", "accepted", None),
        ("Unobtainium", "5", "mg", "2026-11-09T21:30:00", "needs_review", "concept_not_in_catalog"),
    ]  # fmt: skip
    vanco, ne = meds[0], meds[1]
    assert vanco.code is not None and (vanco.code.code, vanco.unit_ucum) == ("11124", "mg")
    assert ne.unit_ucum == "ug/kg/min" and ne.attributes["mar_status"] == "Started"
    assert meds[5].unit_ucum is None  # "units": USP vs international units is not guessed
    assert vanco.citations[0].quote == "Vancomycin 1750 mg IV Given"


def test_mar_rows_need_the_header() -> None:
    no_header = MAR.replace("Time Medication Dose Route Status By Comment\n", "")
    found, _ = rules.extract_page(document_id=DOC, page=_page(no_header), ctx=rules.PageContext())
    assert not [f for f in found if f.kind is FindingKind.MEDICATION]


# --------------------------------------------------------------------------- LLM grounding


def test_llm_medication_needs_the_status_and_dose_in_the_source() -> None:
    page = _page(NOTE)
    given = _raw(page, "Vancomycin 1750 mg IV was given", dose="1750 mg", route="IV", status="given")
    ordered = _raw(page, "Ceftriaxone 2 g IV is ordered", dose="2 g", route="IV", status="given")
    made_up_dose = _raw(page, "Vancomycin 1750 mg IV was given", dose="1000 mg", status="given")
    found, issues = ground_raw_extractions(document_id=DOC, page=page, raws=[given, ordered])
    assert not issues
    g, o = found
    assert g.status is FindingStatus.ACCEPTED and g.code is not None and g.code.code == "11124"
    assert (g.value, g.unit_ucum, g.label) == (1750.0, "mg", "Vancomycin")
    # the model said "given" but the sentence says "ordered": never accepted as given
    assert o.status is FindingStatus.NEEDS_REVIEW and o.status_reason == "status_not_in_source:given"

    (d,), _ = ground_raw_extractions(document_id=DOC, page=page, raws=[made_up_dose])
    assert d.status_reason == "dose_not_in_source" and d.value is None


def test_rules_and_llm_disagreeing_on_status_is_a_conflict() -> None:
    page = _page(MAR)
    rule = _mar_findings()[3]  # Lisinopril 20 mg PO HELD
    llm, _ = ground_raw_extractions(
        document_id=DOC,
        page=page,
        raws=[_raw(page, "Lisinopril 20 mg PO HELD", dose="20 mg", route="PO", status="given")],
    )
    (merged,) = reconcile_page([rule], llm)
    assert merged.reconciliation_status is ReconciliationStatus.CONFLICT
    assert "status(rules=held,llm=given)" in (merged.status_reason or "")


# --------------------------------------------------------------------------- FHIR


def _map(doc: FindingsDocument, findings: list[Finding]) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    result = map_findings(doc.model_copy(update={"findings": findings}))
    resources = {
        e.finding_id: e.resource
        for e in result.entries
        if e.finding_id and e.resource["resourceType"] == "MedicationAdministration"
    }
    return resources, {o.finding_id or "": o.reason or "" for o in result.skipped}


def test_administrations_become_medication_administration_with_dose_rate_and_route(
    findings_doc: FindingsDocument,
) -> None:
    meds = _mar_findings()
    resources, skipped = _map(findings_doc, meds)
    vanco, ne_start, ne_rate = (resources[f.finding_id] for f in meds[:3])
    assert vanco["status"] == "completed"
    assert vanco["medicationCodeableConcept"]["coding"][0]["code"] == "11124"
    assert vanco["dosage"]["dose"] == {
        "value": 1750.0,
        "unit": "mg",
        "system": "http://unitsofmeasure.org",
        "code": "mg",
    }
    assert vanco["dosage"]["route"]["coding"][0]["code"] == "47625008"
    assert vanco["dosage"]["text"] == "1750 mg IV"
    assert vanco["effectiveDateTime"] == "2026-11-09"  # date only; the stated time is in the extension
    assert any(x["url"].endswith("evidence-citation") for x in vanco["extension"])
    assert (ne_start["status"], ne_rate["status"]) == ("in-progress", "in-progress")
    assert ne_rate["dosage"]["rateQuantity"]["code"] == "ug/kg/min" and "dose" not in ne_rate["dosage"]
    heparin = resources[meds[5].finding_id]
    assert heparin["dosage"]["dose"] == {"value": 5000.0, "unit": "units"}
    # a heparin drip in units/h is a rate, still without a UCUM code ("U" is the enzyme unit)
    drip = meds[5].model_copy(update={"value": 18.0, "unit": "units/h", "unit_ucum": None})
    drip_res, _ = _map(findings_doc, [drip])
    assert drip_res[drip.finding_id]["dosage"]["rateQuantity"] == {"value": 18.0, "unit": "units/h"}
    # held / discontinued / uncoded: reported, never converted as given
    assert skipped[meds[3].finding_id].startswith("finding_status:needs_review:medication_not_administered")
    assert meds[6].finding_id in skipped


def test_an_accepted_administration_without_a_time_is_skipped(findings_doc: FindingsDocument) -> None:
    no_time = _mar_findings()[0].model_copy(update={"effective_time": None})
    resources, skipped = _map(findings_doc, [no_time])
    assert not resources and skipped[no_time.finding_id] == "medication_administration_without_time"
