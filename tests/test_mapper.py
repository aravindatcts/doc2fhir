from __future__ import annotations

from typing import Any

from doc2fhir_contracts import (
    Finding,
    FindingKind,
    FindingsDocument,
    FindingStatus,
    Polarity,
    ResourceOutcomeStatus,
)
from doc2fhir_fhir import citations as cz
from doc2fhir_fhir.mapper import map_findings


def _resources(doc: FindingsDocument, **kw: Any) -> list[dict[str, Any]]:
    return [e.resource for e in map_findings(doc, **kw).entries]


def _sub(ext: dict[str, Any], name: str) -> list[Any]:
    return [
        next(v for k, v in s.items() if k.startswith("value")) for s in ext["extension"] if s["url"] == name
    ]


def _negated_dx(f: Finding) -> bool:
    return f.kind is FindingKind.DIAGNOSIS and f.polarity is Polarity.NEGATED


def test_only_accepted_findings_are_converted(findings_doc: FindingsDocument) -> None:
    m = map_findings(findings_doc)
    converted = {
        e.finding_id for e in m.entries if e.finding_id and e.resource["resourceType"] != "Provenance"
    }
    accepted = {
        f.finding_id
        for f in findings_doc.findings
        if f.status is FindingStatus.ACCEPTED and not _negated_dx(f)
    }
    assert converted == accepted
    assert {s.finding_id for s in m.skipped} == {
        f.finding_id
        for f in findings_doc.findings
        if f.status is not FindingStatus.ACCEPTED or _negated_dx(f)
    }
    assert all(s.status is ResourceOutcomeStatus.SKIPPED and s.reason for s in m.skipped)


def test_citations_in_meta_extension_and_provenance(findings_doc: FindingsDocument) -> None:
    res = _resources(findings_doc)
    by_id = {f"{r['resourceType']}/{r['id']}": r for r in res}
    lactate_f = next(f for f in findings_doc.findings if f.label == "Lactate")
    obs = by_id[f"Observation/d2f-{lactate_f.finding_id}"]
    c = lactate_f.citations[0]

    # 1. meta.source + tags
    assert obs["meta"]["source"] == (
        f"urn:doc2fhir:document:{c.document_id}:page:2:chars:{c.char_start}-{c.char_end}"
    )
    assert "#" not in obs["meta"]["source"]
    tags = {(t["system"], t["code"]) for t in obs["meta"]["tag"]}
    assert (cz.TAG_SOURCE_SYSTEM, "doc2fhir") in tags
    assert (cz.TAG_GROUNDING, "exact") in tags

    # 2. citation extension
    (ext,) = [e for e in obs["extension"] if e["url"] == cz.EXT_CITATION]
    assert _sub(ext, "quote") == ["Lactate 4.2 mmol/L"]
    assert _sub(ext, "page") == [2]
    assert len(_sub(ext, "bbox")) == 3

    # 3. Provenance -> DocumentReference with the same citation
    prov = [
        r
        for r in res
        if r["resourceType"] == "Provenance" and r["target"][0]["reference"] == f"Observation/{obs['id']}"
    ]
    assert len(prov) == 1
    entity = prov[0]["entity"][0]
    assert entity["what"]["reference"].startswith("DocumentReference/d2f-doc-")
    assert _sub(entity["extension"][0], "quote") == ["Lactate 4.2 mmol/L"]

    # identifier ties the resource back to the finding
    assert obs["identifier"] == [{"system": cz.ID_FINDING, "value": lactate_f.finding_id}]
    assert obs["derivedFrom"][0]["reference"].startswith("DocumentReference/")


def test_document_reference_identifies_the_pdf(findings_doc: FindingsDocument) -> None:
    (docref,) = [r for r in _resources(findings_doc) if r["resourceType"] == "DocumentReference"]
    assert docref["identifier"][0]["value"] == findings_doc.source.document_id
    assert docref["content"][0]["attachment"]["title"] == "sample.pdf"


AKI = "14669001"  # sample.pdf: "No evidence of acute kidney injury."


def test_negated_diagnosis_is_not_converted_by_default(findings_doc: FindingsDocument) -> None:
    # A refuted Condition is shown as a diagnosis by viewers and plain Condition searches that ignore
    # verificationStatus, so by default it is skipped with a reason instead.
    m = map_findings(findings_doc)
    conds = [e.resource for e in m.entries if e.resource["resourceType"] == "Condition"]
    assert not [c for c in conds if c["code"]["coding"][0]["code"] == AKI]
    assert all(c["verificationStatus"]["coding"][0]["code"] == "confirmed" for c in conds)
    (aki,) = [f for f in findings_doc.findings if f.code and f.code.code == AKI]
    (skip,) = [s for s in m.skipped if s.finding_id == aki.finding_id]
    assert skip.status is ResourceOutcomeStatus.SKIPPED and skip.reason == "negated_mention"
    assert aki.status is FindingStatus.ACCEPTED  # the extraction itself is right; only conversion skips it


def test_refuted_condition_on_request_has_no_clinical_status(findings_doc: FindingsDocument) -> None:
    conds = [
        r for r in _resources(findings_doc, emit_refuted_conditions=True) if r["resourceType"] == "Condition"
    ]
    aki = next(c for c in conds if c["code"]["coding"][0]["code"] == AKI)
    assert aki["verificationStatus"]["coding"][0]["code"] == "refuted"
    assert "clinicalStatus" not in aki
    shock = next(c for c in conds if c["code"]["coding"][0]["code"] == "76571007")
    assert shock["verificationStatus"]["coding"][0]["code"] == "confirmed"
    assert shock["clinicalStatus"]["coding"][0]["code"] == "active"


def test_time_without_zone_is_flagged_and_kept_in_extension(findings_doc: FindingsDocument) -> None:
    m = map_findings(findings_doc)
    obs = next(e.resource for e in m.entries if e.resource["resourceType"] == "Observation")
    assert obs["effectiveDateTime"] == "2026-11-02"
    stated = [e for e in obs["extension"] if e["url"] == cz.EXT_STATED_TIME]
    assert stated and stated[0]["valueString"].startswith("2026-11-02T")
    assert any(i.code == "timezone_unknown_time_kept_in_extension" for i in m.issues)


def test_assumed_timezone_keeps_full_time(findings_doc: FindingsDocument) -> None:
    m = map_findings(findings_doc, assume_timezone="America/Los_Angeles")
    obs = next(e.resource for e in m.entries if e.resource["resourceType"] == "Observation")
    assert obs["effectiveDateTime"].startswith("2026-11-02T05:40:00-08:00")
    assert any(i.code == "timezone_assumed" for i in m.issues)


def test_ids_are_deterministic(findings_doc: FindingsDocument) -> None:
    a = [f"{r['resourceType']}/{r['id']}" for r in _resources(findings_doc)]
    b = [f"{r['resourceType']}/{r['id']}" for r in _resources(findings_doc)]
    assert a == b and len(set(a)) == len(a)
    assert all(len(x.split("/")[1]) <= 64 for x in a)


def test_bundle_uses_put_with_deterministic_ids(findings_doc: FindingsDocument) -> None:
    bundle = map_findings(findings_doc).bundle()
    assert bundle["type"] == "transaction"
    for e in bundle["entry"]:
        r = e["resource"]
        assert e["request"] == {"method": "PUT", "url": f"{r['resourceType']}/{r['id']}"}


def test_no_patient_means_nothing_converted(findings_doc: FindingsDocument) -> None:
    doc = findings_doc.model_copy(update={"patient": None})
    m = map_findings(doc)
    assert m.entries == []
    assert len(m.skipped) == len(doc.findings)
    assert any(i.code == "no_patient" for i in m.issues)
