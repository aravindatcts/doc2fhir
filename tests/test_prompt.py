"""The LLM prompt and its few-shot examples must agree with LangExtract and with the grounding code.

No model is run. These guard against prompt edits that would silently lose extractions (a competing output
format makes LangExtract drop the whole chunk, because parse errors are suppressed) or ask for things the
grounding code rejects.
"""

from __future__ import annotations

import re

from doc2fhir_extract.llm import CLASS_TO_KIND, allowed_values
from doc2fhir_extract.prompts import EXAMPLE_EXTRACTIONS, EXAMPLE_TEXT, PROMPT

# Attributes the grounding code reads, per class. Anything else only costs output tokens.
USED_ATTRIBUTES = {
    "lab": {"name", "value", "unit"},
    "vital": {"name", "value", "unit"},
    "diagnosis": {"polarity", "experiencer", "certainty"},
    "medication": {"dose", "route", "status"},
    "procedure": {"status"},
}


def test_prompt_has_no_unfilled_placeholder_or_competing_output_format() -> None:
    # Nothing fills placeholders: LangExtract appends the page text after the examples.
    assert "{{" not in PROMPT and "}}" not in PROMPT
    # LangExtract parses {"extractions": [{"<class>": ..., "<class>_attributes": {...}}]} (shown by the
    # examples); any other format makes it drop the chunk.
    assert not re.search(r'"(facts|class|text|attributes)"\s*:', PROMPT)
    assert "same format as the examples" in PROMPT


def test_prompt_classes_match_the_code() -> None:
    for cls in CLASS_TO_KIND:
        assert f"## {cls}\n" in PROMPT


def test_examples_are_verbatim_and_use_only_read_attributes_with_allowed_values() -> None:
    for cls, text, attrs in EXAMPLE_EXTRACTIONS:
        assert cls in CLASS_TO_KIND
        assert text in EXAMPLE_TEXT, f"example text not verbatim: {text!r}"
        assert set(attrs) <= USED_ATTRIBUTES[cls], f"{cls} {text!r} has unused attributes {set(attrs)}"
        for key, allowed in allowed_values(CLASS_TO_KIND[cls]).items():
            if key in attrs:
                assert attrs[key] in allowed, f"{cls} {text!r}: {key}={attrs[key]!r}"
        if "name" in attrs:
            assert attrs["name"].lower() in text.lower(), f"name not as written: {attrs['name']!r}"
        if "value" in attrs:
            assert re.fullmatch(r"\d+(?:\.\d+)?(?:/\d+)?", attrs["value"]), attrs["value"]


def test_examples_show_skipping_non_numeric_results_and_bare_condition_words() -> None:
    assert "Troponin <0.01" in EXAMPLE_TEXT
    assert not any("Troponin" in text for _, text, _ in EXAMPLE_EXTRACTIONS)
    negated = [t for cls, t, a in EXAMPLE_EXTRACTIONS if cls == "diagnosis" and a["polarity"] == "negated"]
    assert negated and all(not t.lower().startswith(("no ", "not ", "denies")) for t in negated)


def test_prompt_status_values_match_the_code() -> None:
    for cls in ("medication", "procedure"):
        section = PROMPT.split(f"## {cls}\n", 1)[1].split("\n## ", 1)[0]
        line = next(ln for ln in section.splitlines() if ln.startswith("- status:"))
        listed = {v.strip(" .") for v in re.split(r",| or ", line.removeprefix("- status:"))}
        assert listed == allowed_values(CLASS_TO_KIND[cls])["status"]
