"""LLM extraction prompt loader and few-shot examples."""

from __future__ import annotations

from importlib import resources


def load_prompt(name: str = "clinical_extraction.txt") -> str:
    """Load a prompt template from the `doc2fhir_extract.prompts` package data."""
    return resources.files(__package__).joinpath(name).read_text(encoding="utf-8").strip()


PROMPT = load_prompt()

# Must match the prompt: names as written, only numeric results ("Troponin <0.01" is deliberately not
# extracted), diagnosis text is only the condition words, and attribute values are those allowed by
# llm.allowed_values (tests/test_prompt.py checks this).
EXAMPLE_TEXT = (
    "Seen at 07:00. Pulse 104, BP 96/60, SpO2 91% on 2 L. Procalcitonin 3.2 ng/mL and creatinine rose to "
    "1.8 mg/dL overnight. Troponin <0.01 ng/mL. Impression: urosepsis; no evidence of endocarditis. "
    "Rule out pulmonary embolism. Sister with lupus. Started piperacillin-tazobactam 4.5 g IV q6h. "
    "Foley catheter placed."
)

EXAMPLE_EXTRACTIONS: list[tuple[str, str, dict[str, str]]] = [
    ("vital", "Pulse 104", {"name": "Pulse", "value": "104"}),
    ("vital", "BP 96/60", {"name": "BP", "value": "96/60"}),
    ("vital", "SpO2 91%", {"name": "SpO2", "value": "91", "unit": "%"}),
    ("lab", "Procalcitonin 3.2 ng/mL", {"name": "Procalcitonin", "value": "3.2", "unit": "ng/mL"}),
    ("lab", "creatinine rose to 1.8 mg/dL", {"name": "creatinine", "value": "1.8", "unit": "mg/dL"}),
    ("diagnosis", "urosepsis", {"polarity": "affirmed", "experiencer": "patient", "certainty": "certain"}),
    ("diagnosis", "endocarditis", {"polarity": "negated", "experiencer": "patient", "certainty": "certain"}),
    (
        "diagnosis",
        "pulmonary embolism",
        {"polarity": "affirmed", "experiencer": "patient", "certainty": "suspected"},
    ),
    ("diagnosis", "lupus", {"polarity": "affirmed", "experiencer": "family", "certainty": "certain"}),
    (
        "medication",
        "piperacillin-tazobactam 4.5 g IV q6h",
        {"dose": "4.5 g", "route": "IV", "status": "given"},
    ),
    ("procedure", "Foley catheter placed", {"status": "performed"}),
]

__all__ = ["EXAMPLE_EXTRACTIONS", "EXAMPLE_TEXT", "PROMPT", "load_prompt"]
