"""Live test against a real FHIR server. Run with: uv run pytest -m live

Uses DOC2FHIR_FHIR_SERVER (default http://localhost:8080/fhir). Loads one synthetic patient, tagged
doc2fhir, with deterministic ids, so repeated runs update the same resources instead of adding new ones.
"""

from __future__ import annotations

import os

import httpx
import pytest
from doc2fhir_contracts import FindingsDocument, ResourceOutcomeStatus
from doc2fhir_fhir import citations as cz
from doc2fhir_fhir.client import FhirClient
from doc2fhir_fhir.loader import convert_and_load

SERVER = os.environ.get("DOC2FHIR_FHIR_SERVER", "http://localhost:8080/fhir")

pytestmark = pytest.mark.live


def _get(path: str) -> dict:  # type: ignore[type-arg]
    r = httpx.get(f"{SERVER}/{path}", headers={"Accept": "application/fhir+json"}, timeout=60)
    r.raise_for_status()
    return r.json()  # type: ignore[no-any-return]


def test_load_and_trace_back_to_source(findings_doc: FindingsDocument) -> None:
    with FhirClient(SERVER) as client:
        report, _ = convert_and_load(findings_doc, client=client)
    held = [o for o in report.outcomes if o.status is ResourceOutcomeStatus.HELD_BACK]
    assert not held, [(o.local_id, o.reason) for o in held]
    assert report.summary.resources_loaded == report.summary.resources_total

    lactate = next(f for f in findings_doc.findings if f.label == "Lactate")
    obs = _get(f"Observation/d2f-{lactate.finding_id}")
    assert obs["meta"]["source"].startswith(
        f"urn:doc2fhir:document:{findings_doc.source.document_id}:page:2:"
    )
    assert any(t["code"] == "doc2fhir" for t in obs["meta"]["tag"])
    ext = next(e for e in obs["extension"] if e["url"] == cz.EXT_CITATION)
    assert {"url": "quote", "valueString": "Lactate 4.2 mmol/L"} in ext["extension"]

    prov = _get(f"Provenance?target=Observation/d2f-{lactate.finding_id}")
    assert prov.get("total", len(prov.get("entry", []))) >= 1

    # Search everything doc2fhir created for this document via the finding identifier / tag.
    tagged = _get(
        f"Observation?_tag={cz.TAG_SOURCE_SYSTEM}%7Cdoc2fhir&identifier={cz.ID_FINDING}%7C{lactate.finding_id}"
    )
    assert len(tagged.get("entry", [])) == 1


def test_reload_does_not_duplicate(findings_doc: FindingsDocument) -> None:
    with FhirClient(SERVER) as client:
        report, _ = convert_and_load(findings_doc, client=client, validate=False)
    loaded = [o for o in report.outcomes if o.status is not ResourceOutcomeStatus.SKIPPED]
    assert loaded and all(o.status is ResourceOutcomeStatus.UPDATED for o in loaded)
