"""Encounter events (rules only): face-sheet fields and timeline lines, one Encounter per document, and the
timeline's location lanes. Synthetic text only."""

from __future__ import annotations

from typing import Any

from doc2fhir_api.timeline import ServerSnapshot, build_timeline
from doc2fhir_contracts import Finding, FindingKind, FindingsDocument
from doc2fhir_extract import rules
from doc2fhir_extract.pdf import PageText
from doc2fhir_fhir.citations import EXT_STATED_TIME, ID_ENCOUNTER
from doc2fhir_fhir.mapper import map_findings

DOC = "e" * 64

FACE = """FACE SHEET AND ENCOUNTER TIMELINE
MRN: SYN-000456    Encounter: SYN-ENC-1    Admit type: Emergency
Arrival: 11/09/2026 04:58 (ED)    ICU admit: 11/09/2026 07:20    ICU transfer out: 11/11/2026 14:15
Encounter timeline (key events, all times local)
11/09/2026 04:58  Arrival in Emergency Department by EMS
11/09/2026 05:40  ED provider evaluation; sepsis alert called
11/09/2026 07:20  Admitted to Medical ICU, bed 12
11/11/2026 14:15  Transferred to medical floor, room 5W-08
"""


def _page(text: str, n: int = 1) -> PageText:
    return PageText(page_number=n, width_pt=612.0, height_pt=792.0, rotation=0, text=text)


def _events(text: str = FACE) -> list[Finding]:
    found, _ = rules.extract_page(document_id=DOC, page=_page(text), ctx=rules.PageContext())
    return [f for f in found if f.kind is FindingKind.ENCOUNTER]


def test_stated_events_with_the_same_event_stated_twice_merged() -> None:
    got = [
        (f.attributes["event"], f.effective_time, f.attributes.get("location"), f.label) for f in _events()
    ]
    assert got == [
        ("arrival", "2026-11-09T04:58:00", "Emergency Department", "Arrival in Emergency Department"),
        ("admission", "2026-11-09T07:20:00", "Medical ICU, bed 12", "Admitted to Medical ICU, bed 12"),
        ("transfer_out", "2026-11-11T14:15:00", "ICU", "ICU transfer out"),
        ("transfer", "2026-11-11T14:15:00", "medical floor, room 5W-08", "Transferred to medical floor, room 5W-08"),  # noqa: E501
    ]  # fmt: skip
    arrival = _events()[0]
    # the face-sheet field and the timeline line state the same arrival: one finding citing both
    assert [c.quote for c in arrival.citations] == [
        "11/09/2026 04:58  Arrival in Emergency Department",
        "Arrival: 11/09/2026 04:58 (ED)",
    ]
    assert all(f.attributes["encounter_id"] == "SYN-ENC-1" for f in _events())
    assert all(f.status.value == "accepted" for f in _events())


def test_a_time_without_a_date_is_not_an_encounter_event() -> None:
    assert _events("07:20 arrived MICU bed 12\nAdmit type: Emergency\n") == []


def _encounter(findings_doc: FindingsDocument, events: list[Finding]) -> tuple[dict[str, Any], Any]:
    result = map_findings(findings_doc.model_copy(update={"findings": events}))
    (enc,) = [e.resource for e in result.entries if e.resource["resourceType"] == "Encounter"]
    return enc, result


def test_one_encounter_with_stated_stays_and_no_inferred_ends(findings_doc: FindingsDocument) -> None:
    events = _events()
    enc, result = _encounter(findings_doc, events)
    assert enc["identifier"][0] == {"system": ID_ENCOUNTER, "value": "SYN-ENC-1"}
    assert enc["class"]["code"] == "IMP"
    assert enc["status"] == "unknown"  # no discharge is stated
    assert enc["period"]["start"] == "2026-11-09" and "end" not in enc["period"]
    assert enc["period"]["_start"]["extension"][0] == {
        "url": EXT_STATED_TIME,
        "valueString": "2026-11-09T04:58:00",
    }
    ed, icu, floor = enc["location"]
    assert ed["location"]["display"] == "Emergency Department"
    assert "end" not in ed["period"]  # leaving the ED is not stated; the ICU admission does not imply it
    assert icu["period"]["_end"]["extension"][0]["valueString"] == "2026-11-11T14:15:00"  # "ICU transfer out"
    assert "end" not in floor["period"]
    assert len(icu["extension"]) == 3  # timeline line, "ICU admit:" field, "ICU transfer out:" field
    # every event is converted, each with its own Provenance on the Encounter
    provs = [e for e in result.entries if e.resource["resourceType"] == "Provenance"]
    enc_provs = [p for p in provs if p.resource["target"][0]["reference"] == f"Encounter/{enc['id']}"]
    assert sorted(p.finding_id for p in enc_provs) == sorted(f.finding_id for f in events)
    assert len({p.resource["id"] for p in enc_provs}) == len(events)


def test_discharge_finishes_the_encounter(findings_doc: FindingsDocument) -> None:
    enc, _ = _encounter(findings_doc, _events(FACE + "Discharge: 11/12/2026 11:00\n"))
    assert enc["status"] == "finished"
    assert enc["period"]["end"] == "2026-11-12"


def test_two_encounter_numbers_in_one_document_are_not_merged(findings_doc: FindingsDocument) -> None:
    other = [
        f.model_copy(
            update={"finding_id": "x" * 24, "attributes": {**f.attributes, "encounter_id": "SYN-ENC-2"}}
        )
        for f in _events()[:1]
    ]
    result = map_findings(findings_doc.model_copy(update={"findings": [*_events(), *other]}))
    assert not [e for e in result.entries if e.resource["resourceType"] == "Encounter"]
    assert {o.reason for o in result.skipped} == {"multiple_encounter_ids_in_document"}


def test_timeline_location_lanes_follow_the_stated_periods(findings_doc: FindingsDocument) -> None:
    result = map_findings(findings_doc.model_copy(update={"findings": _events()}))
    t = build_timeline("r1", result.bundle(), ServerSnapshot(status="disabled"))
    lanes = [(s.label, s.start, s.end, s.end_stated, s.basis) for s in t.spans if s.kind == "location"]
    assert lanes == [
        ("Emergency Department", "2026-11-09T04:58:00", None, False, "stated_period"),
        ("Medical ICU, bed 12", "2026-11-09T07:20:00", "2026-11-11T14:15:00", True, "stated_period"),
        ("medical floor, room 5W-08", "2026-11-11T14:15:00", None, False, "stated_period"),
    ]
    stays = [e for d in t.days for e in d.events if "#location-" in e.id]
    assert [e.label for e in stays][0] == "Location: Emergency Department"
    assert all(e.cited for e in stays)
