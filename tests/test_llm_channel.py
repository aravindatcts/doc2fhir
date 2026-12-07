"""LLM channel grounding rules, tested with hand-made raw extractions (no model needed)."""

from __future__ import annotations

from doc2fhir_contracts import (
    Channel,
    FindingKind,
    FindingStatus,
    GroundingStatus,
    Polarity,
)
from doc2fhir_extract import rules
from doc2fhir_extract.llm import RawExtraction, ground_raw_extractions
from doc2fhir_extract.pdf import LoadedDocument, PageText
from doc2fhir_extract.reconcile import reconcile_page

LAB_PAGE = 1  # index into loaded.pages (page 2: lab results)
NOTE_PAGE = 0  # page 1: ED note


def _raw_exact(page: PageText, cls: str, text: str, **attrs: str) -> RawExtraction:
    start = page.text.index(text)
    return RawExtraction(cls, text, dict(attrs), "match_exact", start, start + len(text))


def _run(loaded: LoadedDocument, page_idx: int, raws: list[RawExtraction]):  # type: ignore[no-untyped-def]
    return ground_raw_extractions(
        document_id=loaded.source.document_id, page=loaded.pages[page_idx], raws=raws
    )


def test_exact_lab_is_accepted_with_code_and_llm_citation(loaded: LoadedDocument) -> None:
    page = loaded.pages[LAB_PAGE]
    raw = _raw_exact(page, "lab", "Lactate 4.2 mmol/L", name="Lactate", value="4.2", unit="mmol/L")
    (f,), issues = _run(loaded, LAB_PAGE, [raw])
    assert not issues
    assert f.status is FindingStatus.ACCEPTED
    assert f.code is not None and f.code.code == "2524-7"
    assert (f.value, f.unit_ucum, f.effective_time) == (4.2, "mmol/L", "2026-11-02T06:15:00")
    c = f.citations[0]
    assert c.channel is Channel.LLM and c.grounding_status is GroundingStatus.EXACT
    assert c.quote == "Lactate 4.2 mmol/L" and len(c.bboxes) == 3


def test_text_not_on_page_is_rejected_even_if_langextract_aligned_it(loaded: LoadedDocument) -> None:
    page = loaded.pages[LAB_PAGE]
    real = page.text.index("Lactate 4.2")
    # Like spike S0: LangExtract fuzzy-attached a made-up item to nearby real text.
    fake = RawExtraction("medication", "meropenem 1 g IV", {}, "match_fuzzy", real, real + 11)
    findings, issues = _run(loaded, LAB_PAGE, [fake])
    assert findings == []
    assert [i.code for i in issues] == ["llm_ungrounded_rejected"]


def test_value_not_in_matched_text_is_rejected(loaded: LoadedDocument) -> None:
    page = loaded.pages[LAB_PAGE]
    raw = _raw_exact(page, "lab", "Lactate 4.2 mmol/L", name="Lactate", value="6.8", unit="mmol/L")
    findings, issues = _run(loaded, LAB_PAGE, [raw])
    assert findings == []
    assert [i.code for i in issues] == ["llm_value_not_in_source"]


def test_unit_inside_value_is_split_off(loaded: LoadedDocument) -> None:
    page = loaded.pages[LAB_PAGE]
    raw = _raw_exact(page, "lab", "Lactate 4.2 mmol/L", name="Lactate", value="4.2 mmol/L")
    (f,), issues = _run(loaded, LAB_PAGE, [raw])
    assert not issues
    assert f.status is FindingStatus.ACCEPTED
    assert (f.value, f.unit_ucum) == (4.2, "mmol/L")


def test_unit_inside_value_with_wrong_number_is_still_rejected(loaded: LoadedDocument) -> None:
    page = loaded.pages[LAB_PAGE]
    raw = _raw_exact(page, "lab", "Lactate 4.2 mmol/L", name="Lactate", value="6.8 mmol/L")
    findings, issues = _run(loaded, LAB_PAGE, [raw])
    assert findings == [] and [i.code for i in issues] == ["llm_value_not_in_source"]


def test_reworded_quote_goes_to_review_not_accepted(loaded: LoadedDocument) -> None:
    # Page says "Lactate 4.2 mmol/L  H   Ref 0.5-2.2"; model reorders the words.
    raw = RawExtraction("lab", "4.2 mmol/L Lactate", {"name": "Lactate", "value": "4.2"}, "none")
    (f,), _ = _run(loaded, LAB_PAGE, [raw])
    assert f.status is FindingStatus.NEEDS_REVIEW
    assert f.status_reason and "reworded_quote_words_in_one_sentence" in f.status_reason
    assert f.citations[0].grounding_status is GroundingStatus.FUZZY


def test_unit_added_by_model_is_not_used(loaded: LoadedDocument) -> None:
    page = loaded.pages[LAB_PAGE]
    raw = _raw_exact(page, "lab", "Glucose 142", name="Glucose", value="142", unit="mg/dL")
    (f,), _ = _run(loaded, LAB_PAGE, [raw])
    assert f.status is FindingStatus.NEEDS_REVIEW
    assert f.unit is None and f.code is None
    assert f.status_reason and "unit_not_in_source:mg/dL" in f.status_reason


def test_inherent_unit_added_by_model_is_tolerated(loaded: LoadedDocument) -> None:
    page = loaded.pages[NOTE_PAGE]
    raw = _raw_exact(page, "vital", "HR 118", name="heart rate", value="118", unit="bpm")
    (f,), _ = _run(loaded, NOTE_PAGE, [raw])
    assert f.status is FindingStatus.ACCEPTED
    assert (f.unit, f.unit_ucum) == (None, "/min")


def test_blood_pressure_is_split(loaded: LoadedDocument) -> None:
    page = loaded.pages[NOTE_PAGE]
    raw = _raw_exact(page, "vital", "BP 84/50 mmHg", name="blood pressure", value="84/50", unit="mmHg")
    findings, _ = _run(loaded, NOTE_PAGE, [raw])
    assert {(f.code.code if f.code else None, f.value) for f in findings} == {
        ("8480-6", 84.0),
        ("8462-4", 50.0),
    }
    assert all(f.status is FindingStatus.ACCEPTED for f in findings)


def test_diagnosis_context_disagreement_goes_to_review(loaded: LoadedDocument) -> None:
    page = loaded.pages[NOTE_PAGE]
    # Text: "No evidence of acute kidney injury." -> negated. Model says affirmed.
    raw = _raw_exact(page, "diagnosis", "acute kidney injury", polarity="affirmed")
    (f,), _ = _run(loaded, NOTE_PAGE, [raw])
    assert f.status is FindingStatus.NEEDS_REVIEW
    assert f.polarity is Polarity.NEGATED  # deterministic context on the fields
    assert f.attributes["polarity"] == "affirmed"  # model's label kept for review
    assert f.status_reason and "context_disagreement:polarity(llm=affirmed,text=negated)" in f.status_reason


def test_diagnosis_context_agreement_is_accepted(loaded: LoadedDocument) -> None:
    page = loaded.pages[NOTE_PAGE]
    raw = _raw_exact(page, "diagnosis", "acute kidney injury", polarity="negated", certainty="certain")
    (f,), _ = _run(loaded, NOTE_PAGE, [raw])
    assert f.status is FindingStatus.ACCEPTED and f.polarity is Polarity.NEGATED


def test_invalid_attribute_value_goes_to_review(loaded: LoadedDocument) -> None:
    page = loaded.pages[NOTE_PAGE]
    raw = _raw_exact(page, "diagnosis", "Septic shock", polarity="suspected")
    (f,), _ = _run(loaded, NOTE_PAGE, [raw])
    assert f.status is FindingStatus.NEEDS_REVIEW
    assert f.status_reason and "invalid_attribute:polarity=suspected" in f.status_reason


def test_medication_not_in_catalog_is_kept_for_review(loaded: LoadedDocument) -> None:
    page = loaded.pages[NOTE_PAGE]
    raw = _raw_exact(page, "medication", "Septic shock")  # any text on the page will do
    (f,), _ = _run(loaded, NOTE_PAGE, [raw])
    assert f.kind is FindingKind.MEDICATION and f.code is None
    assert f.status is FindingStatus.NEEDS_REVIEW
    assert f.status_reason == "concept_not_in_catalog;status_not_stated"


def test_unknown_class_and_duplicates(loaded: LoadedDocument) -> None:
    page = loaded.pages[LAB_PAGE]
    lab = _raw_exact(page, "lab", "Lactate 4.2 mmol/L", name="Lactate", value="4.2", unit="mmol/L")
    odd = RawExtraction("allergy", "Lactate", {}, "match_exact", 0, 7)
    findings, issues = _run(loaded, LAB_PAGE, [lab, lab, odd])
    assert len(findings) == 1
    assert [i.code for i in issues] == ["llm_unknown_class"]


DOC_ID = "0" * 64


def _page(text: str) -> PageText:
    return PageText(page_number=1, width_pt=612.0, height_pt=792.0, rotation=0, text=text)


def test_single_letter_unit_inside_word_is_not_treated_as_on_page() -> None:
    # "c" appears in "Core" and "f" appears in "Afebrile"; neither is a stated unit.
    p_c = _page("Core Temp 101.4")
    (f_c,), _ = ground_raw_extractions(
        document_id=DOC_ID,
        page=p_c,
        raws=[_raw_exact(p_c, "vital", "Core Temp 101.4", name="Temp", value="101.4", unit="C")],
    )
    assert f_c.status is FindingStatus.NEEDS_REVIEW
    assert f_c.unit is None and f_c.unit_ucum is None
    assert f_c.status_reason and "unit_not_in_source:C" in f_c.status_reason

    p_f = _page("Afebrile, Temp 37.0")
    (f_f,), _ = ground_raw_extractions(
        document_id=DOC_ID,
        page=p_f,
        raws=[_raw_exact(p_f, "vital", "Afebrile, Temp 37.0", name="Temp", value="37.0", unit="F")],
    )
    assert f_f.status is FindingStatus.NEEDS_REVIEW
    assert f_f.unit is None and f_f.unit_ucum is None
    assert f_f.status_reason and "unit_not_in_source:F" in f_f.status_reason


def test_blood_pressure_value_not_in_source_is_rejected(loaded: LoadedDocument) -> None:
    page = loaded.pages[NOTE_PAGE]
    raw = _raw_exact(page, "vital", "BP 84/50 mmHg", name="blood pressure", value="120/80", unit="mmHg")
    findings, issues = _run(loaded, NOTE_PAGE, [raw])
    assert findings == []
    assert [i.code for i in issues] == ["llm_value_not_in_source"]


def test_blood_pressure_partial_digit_substring_is_rejected() -> None:
    page = _page("BP 184/500 mmHg")
    raw = _raw_exact(page, "vital", "BP 184/500 mmHg", name="blood pressure", value="84/50", unit="mmHg")
    findings, issues = ground_raw_extractions(document_id=DOC_ID, page=page, raws=[raw])
    assert findings == []
    assert [i.code for i in issues] == ["llm_value_not_in_source"]


def test_llm_measurement_safety_guards_flag_historical_target_and_hemolyzed() -> None:
    page = _page(
        "Baseline creatinine 0.9 mg/dL.\nGoal MAP 65 or more.\nPotassium 6.4 mmol/L (specimen hemolyzed)."
    )
    raws = [
        _raw_exact(page, "lab", "creatinine 0.9 mg/dL", name="creatinine", value="0.9", unit="mg/dL"),
        _raw_exact(page, "vital", "MAP 65", name="MAP", value="65"),
        _raw_exact(page, "lab", "Potassium 6.4 mmol/L", name="Potassium", value="6.4", unit="mmol/L"),
    ]
    findings, _ = ground_raw_extractions(document_id=DOC_ID, page=page, raws=raws)
    by_name = {f.label: f for f in findings}
    assert by_name["creatinine"].status is FindingStatus.NEEDS_REVIEW
    assert "historical_value" in (by_name["creatinine"].status_reason or "")
    assert by_name["MAP"].status is FindingStatus.NEEDS_REVIEW
    assert "target_or_threshold_mention" in (by_name["MAP"].status_reason or "")
    assert by_name["Potassium"].status is FindingStatus.NEEDS_REVIEW
    assert "specimen_quality:hemolyzed" in (by_name["Potassium"].status_reason or "")


def test_llm_negated_qualified_diagnosis_is_flagged() -> None:
    page = _page("Ruled out: MRSA pneumonia.")
    raw = _raw_exact(page, "diagnosis", "pneumonia", polarity="negated", certainty="certain")
    (f,), _ = ground_raw_extractions(document_id=DOC_ID, page=page, raws=[raw])
    assert f.status is FindingStatus.NEEDS_REVIEW
    assert f.status_reason and "qualified_term_negated" in f.status_reason
    assert f.attributes.get("qualifier") == "MRSA"


# --------------------------------------------------------------------------- the concept comes from the page
# Regression: the concept (hence the LOINC code) used to come from the model's `name`, unchecked. A value
# under one label, named as another concept with an inherent unit, became an ACCEPTED, exact-grounded
# finding ("Platelets 96" -> heart rate 96 /min, LOINC 8867-4).

HEART_RATE = "8867-4"


def test_value_named_as_another_concept_is_not_accepted_as_it(loaded: LoadedDocument) -> None:
    page = loaded.pages[LAB_PAGE]
    raws = [
        _raw_exact(page, "vital", "Platelets 96", name="Heart rate", value="96"),
        _raw_exact(page, "vital", "Glucose 142", name="Heart rate", value="142"),
    ]
    findings, issues = _run(loaded, LAB_PAGE, raws)
    assert not issues and len(findings) == 2
    for f in findings:
        assert f.status is FindingStatus.NEEDS_REVIEW
        assert f.status_reason and "concept_disagreement:llm=Heart rate" in f.status_reason
        assert f.code is None or f.code.code != HEART_RATE
        assert f.unit_ucum != "/min"
    assert {f.label for f in findings} == {"Platelets", "Glucose"}  # the page's labels, not the model's


def test_misnamed_value_stays_in_review_even_with_accept_if_exact(loaded: LoadedDocument) -> None:
    page = loaded.pages[LAB_PAGE]
    raw = _raw_exact(page, "vital", "Platelets 96", name="Heart rate", value="96")
    llm_f, _ = _run(loaded, LAB_PAGE, [raw])
    rule_f, _ = rules.extract_page(document_id=loaded.source.document_id, page=page)
    out = reconcile_page(rule_f, llm_f, llm_only_policy="accept_if_exact")
    assert not [f for f in out if f.code is not None and f.code.code == HEART_RATE]
    assert all(f.status is not FindingStatus.ACCEPTED for f in out if f.citations[0].channel is Channel.LLM)


def test_bare_value_without_its_label_in_the_quote_goes_to_review(loaded: LoadedDocument) -> None:
    page = loaded.pages[LAB_PAGE]
    (f,), _ = _run(loaded, LAB_PAGE, [_raw_exact(page, "vital", "96", name="Heart rate", value="96")])
    assert f.status is FindingStatus.NEEDS_REVIEW
    assert f.status_reason and "label_not_in_quote" in f.status_reason
    assert "concept_disagreement" in f.status_reason
    assert f.code is None or f.code.code != HEART_RATE


def test_value_with_no_catalog_label_before_it_is_not_in_source() -> None:
    page = _page("Collected: 2026-11-02 06:15\nGlucose 142 mg/dL")
    raw = _raw_exact(page, "vital", "Collected: 2026-11-02 06:15", name="Heart rate", value="15")
    (f,), _ = ground_raw_extractions(document_id=DOC_ID, page=page, raws=[raw])
    assert f.status is FindingStatus.NEEDS_REVIEW
    assert f.status_reason and "concept_not_in_source:Heart rate" in f.status_reason
    assert f.code is None


def test_value_is_bound_to_the_nearest_label_on_a_multi_value_line(loaded: LoadedDocument) -> None:
    page = loaded.pages[NOTE_PAGE]
    quote = "HR 118 RR 26"
    right = _raw_exact(page, "vital", quote, name="Respiratory rate", value="26")
    (rr,), _ = _run(loaded, NOTE_PAGE, [right])
    assert rr.status is FindingStatus.ACCEPTED and rr.code and rr.code.code == "9279-1"
    # 26 is written under RR, not HR: the model's name does not make it a heart rate.
    (hr,), _ = _run(loaded, NOTE_PAGE, [_raw_exact(page, "vital", quote, name="Heart rate", value="26")])
    assert hr.status is FindingStatus.NEEDS_REVIEW and hr.code and hr.code.code == "9279-1"
    assert hr.status_reason and "concept_disagreement:llm=Heart rate,text=RR" in hr.status_reason
    # No name at all: the page decides (the "2" of the label SpO2 is not a number between label and value).
    (spo2,), _ = _run(loaded, NOTE_PAGE, [_raw_exact(page, "vital", "SpO2 89 %", value="89", unit="%")])
    assert spo2.status is FindingStatus.ACCEPTED and spo2.code and spo2.code.code == "59408-5"


def test_number_further_along_the_line_is_not_bound_to_an_earlier_label(loaded: LoadedDocument) -> None:
    page = loaded.pages[LAB_PAGE]
    quote = "Lactate 4.2 mmol/L H Ref 0.5-2.2"
    (f,), _ = _run(loaded, LAB_PAGE, [_raw_exact(page, "lab", quote, name="Lactate", value="2.2")])
    assert f.status is FindingStatus.NEEDS_REVIEW
    assert f.status_reason and "value_not_next_to_label" in f.status_reason


def test_value_must_be_a_whole_number_not_the_front_of_a_decimal(loaded: LoadedDocument) -> None:
    page = loaded.pages[LAB_PAGE]
    raw = _raw_exact(page, "lab", "Lactate 4.2 mmol/L", name="Lactate", value="4", unit="mmol/L")
    findings, issues = _run(loaded, LAB_PAGE, [raw])
    assert findings == []
    assert [i.code for i in issues] == ["llm_value_not_in_source"]


def test_blood_pressure_named_as_another_concept_goes_to_review(loaded: LoadedDocument) -> None:
    page = loaded.pages[NOTE_PAGE]
    raw = _raw_exact(page, "vital", "BP 84/50 mmHg", name="MAP", value="84/50", unit="mmHg")
    findings, _ = _run(loaded, NOTE_PAGE, [raw])
    assert len(findings) == 2
    for f in findings:
        assert f.status is FindingStatus.NEEDS_REVIEW
        assert f.status_reason and "concept_disagreement:llm=MAP,text=BP" in f.status_reason


def test_pair_of_values_under_a_non_bp_label_is_not_coded_as_blood_pressure() -> None:
    page = _page("MAP 84/50 overnight")
    raw = _raw_exact(page, "vital", "MAP 84/50", name="blood pressure", value="84/50")
    findings, _ = ground_raw_extractions(document_id=DOC_ID, page=page, raws=[raw])
    assert len(findings) == 2
    for f in findings:
        assert f.status is FindingStatus.NEEDS_REVIEW and f.code is None
        assert f.status_reason and "pair_of_values_for_label:MAP" in f.status_reason


# --------------------------------------------------------------------------- diagnosis context, status values


def test_context_words_inside_the_quote_still_count(loaded: LoadedDocument) -> None:
    # The prompt asks for the condition words only, but a model may still quote the context with it.
    page = loaded.pages[NOTE_PAGE]
    raws = [
        _raw_exact(page, "diagnosis", "No evidence of acute kidney injury", polarity="negated"),
        _raw_exact(page, "diagnosis", "mother with sepsis", experiencer="family"),
    ]
    (aki, fam), _ = _run(loaded, NOTE_PAGE, raws)
    assert aki.polarity is Polarity.NEGATED and aki.label == "acute kidney injury"
    assert aki.status is FindingStatus.ACCEPTED, aki.status_reason
    # The citation keeps the whole quote.
    assert aki.citations[0].quote == "No evidence of acute kidney injury"
    assert fam.experiencer.value == "family" and fam.label == "sepsis"
    assert "context_disagreement" not in (fam.status_reason or "")


def test_status_values_are_checked_per_class() -> None:
    page = _page("Vancomycin 1250 mg IV discontinued. Central line placed.")
    raws = [
        _raw_exact(page, "medication", "Vancomycin 1250 mg IV", status="discontinued"),
        _raw_exact(page, "procedure", "Central line placed", status="performed"),
        _raw_exact(page, "medication", "Vancomycin 1250 mg IV discontinued", status="performed"),
    ]
    med, proc, bad = ground_raw_extractions(document_id=DOC_ID, page=page, raws=raws)[0]
    assert "invalid_attribute" not in (med.status_reason or "")
    assert "invalid_attribute" not in (proc.status_reason or "")
    assert bad.status_reason and "invalid_attribute:status=performed" in bad.status_reason


def test_measurement_class_comes_from_the_page_concept_not_the_model() -> None:
    # Real MedGemma output on the 100-page chart: "Temp 38.8 C" classed as a lab, then accepted as one
    # (it would become a "laboratory" Observation instead of a vital sign).
    page = _page("Vitals: Temp 38.8 C, BP 84/50 mmHg.\nLactate 4.2 mmol/L")
    raws = [
        _raw_exact(page, "lab", "Temp 38.8 C", name="Temp", value="38.8", unit="C"),
        _raw_exact(page, "lab", "BP 84/50 mmHg", name="BP", value="84/50", unit="mmHg"),
        _raw_exact(page, "vital", "Lactate 4.2 mmol/L", name="Lactate", value="4.2", unit="mmol/L"),
    ]
    temp, sys_bp, dia_bp, lactate = ground_raw_extractions(document_id=DOC_ID, page=page, raws=raws)[0]
    assert temp.kind is FindingKind.VITAL and temp.attributes["llm_class"] == "lab"
    assert sys_bp.kind is FindingKind.VITAL and dia_bp.kind is FindingKind.VITAL
    assert lactate.kind is FindingKind.LAB and lactate.attributes["llm_class"] == "vital"
    assert all(f.status is FindingStatus.ACCEPTED for f in (temp, sys_bp, dia_bp, lactate))

    rule_f, _ = rules.extract_page(document_id=DOC_ID, page=page)
    merged = reconcile_page(rule_f, [temp, sys_bp, dia_bp, lactate])
    assert {f.reconciliation_status.value for f in merged} == {"confirmed_both"}  # same class as the rules
