"""doc2fhir benchmark: record each model's LLM-channel output once, then score every arm offline.

Synthetic charts only (scripts/make_chart.py). Never run this on real patient documents: recordings hold
the model output, which quotes the document.
"""

__version__ = "0.1.0"
