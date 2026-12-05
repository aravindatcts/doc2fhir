"""findings.json -> FHIR R4 transaction Bundle. Deterministic; no LLM involvement.

- Only ACCEPTED findings are converted; everything else is reported as SKIPPED with the reason.
- Resource ids are deterministic (derived from finding ids / MRN / document hash) and entries use PUT,
  so loading the same findings twice does not create duplicates.
- Every resource carries citations (see citations.py) and gets a Provenance pointing at the
  DocumentReference for the source PDF.
- Times: FHIR requires a time zone when a time is given. The document rarely states one, so unless the
  caller supplies `assume_timezone`, only the date is kept in the FHIR element, the stated time is kept in
  an extension, and an issue is recorded. Nothing is invented silently.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from doc2fhir_contracts import (
    Finding,
    FindingKind,
    FindingsDocument,
    FindingStatus,
    Issue,
    Polarity,
    ResourceOutcome,
    ResourceOutcomeStatus,
    Severity,
    Stage,
)

from doc2fhir_fhir import citations as cz

OBS_CATEGORY = "http://terminology.hl7.org/CodeSystem/observation-category"
COND_CLINICAL = "http://terminology.hl7.org/CodeSystem/condition-clinical"
COND_VERIFICATION = "http://terminology.hl7.org/CodeSystem/condition-ver-status"
COND_CATEGORY = "http://terminology.hl7.org/CodeSystem/condition-category"
PROV_AGENT_TYPE = "http://terminology.hl7.org/CodeSystem/provenance-participant-type"
UCUM = "http://unitsofmeasure.org"

SUPPORTED_KINDS = {FindingKind.LAB, FindingKind.VITAL, FindingKind.DIAGNOSIS}


@dataclass
class MappedEntry:
    resource: dict[str, Any]
    finding_id: str | None
    depends_on: list[str] = field(default_factory=list)  # "Type/id" keys this entry references

    @property
    def key(self) -> str:
        return f"{self.resource['resourceType']}/{self.resource['id']}"


@dataclass
class MappingResult:
    entries: list[MappedEntry]
    skipped: list[ResourceOutcome]
    issues: list[Issue]

    def bundle(self, keys: set[str] | None = None) -> dict[str, Any]:
        """Transaction bundle with the given entries (default: all)."""
        selected = [e for e in self.entries if keys is None or e.key in keys]
        return {
            "resourceType": "Bundle",
            "type": "transaction",
            "entry": [
                {
                    "fullUrl": _full_url(e.key),
                    "resource": e.resource,
                    "request": {"method": "PUT", "url": e.key},
                }
                for e in selected
            ],
        }


def _full_url(key: str) -> str:
    return f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, cz.CANONICAL_BASE + '/' + key)}"


def _short_hash(s: str, n: int = 20) -> str:
    return hashlib.sha256(s.encode()).hexdigest()[:n]


def _to_fhir_datetime(
    stated: str, assume_tz: str | None, finding_id: str | None, issues: list[Issue]
) -> tuple[str, dict[str, Any] | None]:
    """Return (FHIR dateTime value, optional stated-time extension)."""
    if "T" not in stated:
        return stated, None
    if assume_tz:
        dt = datetime.fromisoformat(stated).replace(tzinfo=ZoneInfo(assume_tz))
        issues.append(
            Issue(
                severity=Severity.INFO,
                stage=Stage.MAPPING,
                code="timezone_assumed",
                message=f"Time zone {assume_tz} assumed for stated time {stated}.",
                finding_id=finding_id,
            )
        )
        return dt.isoformat(), None
    issues.append(
        Issue(
            severity=Severity.WARNING,
            stage=Stage.MAPPING,
            code="timezone_unknown_time_kept_in_extension",
            message=(
                f"Stated time {stated} has no time zone; FHIR element holds the date only and the full "
                "stated time is kept in the stated-effective-time extension. "
                "Pass --assume-timezone to keep it."
            ),
            finding_id=finding_id,
        )
    )
    return stated.split("T", 1)[0], {"url": cz.EXT_STATED_TIME, "valueString": stated}


def map_findings(doc: FindingsDocument, *, assume_timezone: str | None = None) -> MappingResult:
    issues: list[Issue] = []
    skipped: list[ResourceOutcome] = []
    entries: list[MappedEntry] = []
    tool = f"{doc.extractor.name} {doc.extractor.version}"

    # --- Patient (required: without it nothing can be linked) -------------------------------------
    pat = doc.patient
    mrn = pat.mrn if pat is not None else None
    if pat is None or not mrn:
        issues.append(
            Issue(
                severity=Severity.ERROR,
                stage=Stage.MAPPING,
                code="no_patient",
                message="findings.json has no patient MRN; no resources can be linked, nothing converted.",
            )
        )
        for f in doc.findings:
            skipped.append(_skip(f, "no_patient"))
        return MappingResult(entries=[], skipped=skipped, issues=issues)

    patient_id = f"d2f-pat-{_short_hash(cz.ID_MRN + '|' + mrn)}"
    patient: dict[str, Any] = {
        "resourceType": "Patient",
        "id": patient_id,
        "identifier": [{"system": cz.ID_MRN, "value": mrn}],
    }
    if pat.citations:
        patient["meta"] = cz.citation_meta(pat.citations)
        patient["extension"] = [cz.citation_extension(c) for c in pat.citations]
    else:
        patient["meta"] = {"tag": [cz.SOURCE_TAG]}
    if pat.name:
        family, _, given = pat.name.partition(",")
        name: dict[str, Any] = {"text": pat.name, "family": family.strip()}
        if given.strip():
            name["given"] = given.split()
        patient["name"] = [name]
    if pat.birth_date:
        patient["birthDate"] = pat.birth_date
    patient_ref = {"reference": f"Patient/{patient_id}"}
    entries.append(MappedEntry(patient, None))

    # --- DocumentReference for the source PDF ------------------------------------------------------
    src = doc.source
    docref_id = f"d2f-doc-{src.document_id[:24]}"
    docref = {
        "resourceType": "DocumentReference",
        "id": docref_id,
        "meta": {"tag": [cz.SOURCE_TAG]},
        "identifier": [{"system": cz.ID_DOCUMENT, "value": src.document_id}],
        "status": "current",
        "subject": patient_ref,
        "description": f"Source document for doc2fhir extraction ({src.page_count} pages)",
        "content": [
            {
                "attachment": {
                    "contentType": src.media_type,
                    "title": src.filename,
                    "size": src.size_bytes,
                }
            }
        ],
    }
    docref_ref = {"reference": f"DocumentReference/{docref_id}"}
    entries.append(MappedEntry(docref, None, depends_on=[f"Patient/{patient_id}"]))
    entries.append(
        _provenance(patient["id"], "Patient", pat.citations, docref_id, doc.extracted_at, tool, None)
    )

    # --- findings ---------------------------------------------------------------------------------
    for f in doc.findings:
        if f.status is not FindingStatus.ACCEPTED:
            skipped.append(_skip(f, f"finding_status:{f.status.value}:{f.status_reason or ''}".rstrip(":")))
            continue
        if f.kind not in SUPPORTED_KINDS:
            skipped.append(_skip(f, f"unsupported_kind:{f.kind.value}"))
            continue
        if f.code is None:
            skipped.append(_skip(f, "no_code"))
            continue
        if f.kind in (FindingKind.LAB, FindingKind.VITAL):
            res = _observation(f, patient_ref, docref_ref, assume_timezone, issues)
        else:
            res = _condition(f, patient_ref, docref_ref, assume_timezone, issues)
        entries.append(
            MappedEntry(
                res, f.finding_id, depends_on=[f"Patient/{patient_id}", f"DocumentReference/{docref_id}"]
            )
        )
        entries.append(
            _provenance(
                res["id"], res["resourceType"], f.citations, docref_id, doc.extracted_at, tool, f.finding_id
            )
        )

    return MappingResult(entries=entries, skipped=skipped, issues=issues)


def _skip(f: Finding, reason: str) -> ResourceOutcome:
    return ResourceOutcome(
        resource_type="Observation" if f.kind in (FindingKind.LAB, FindingKind.VITAL) else "Condition",
        local_id=f"finding/{f.finding_id}",
        finding_id=f.finding_id,
        status=ResourceOutcomeStatus.SKIPPED,
        reason=reason,
    )


def _common(f: Finding, resource_type: str) -> dict[str, Any]:
    return {
        "resourceType": resource_type,
        "id": f"d2f-{f.finding_id}",
        "meta": cz.citation_meta(f.citations, finding_status=f.status.value),
        "extension": [cz.citation_extension(c) for c in f.citations],
        "identifier": [{"system": cz.ID_FINDING, "value": f.finding_id}],
    }


def _codeable(f: Finding) -> dict[str, Any]:
    assert f.code is not None
    coding: dict[str, Any] = {"system": f.code.system, "code": f.code.code}
    if f.code.display:
        coding["display"] = f.code.display
    return {"coding": [coding], "text": f.label}


def _observation(
    f: Finding,
    patient_ref: dict[str, Any],
    docref_ref: dict[str, Any],
    tz: str | None,
    issues: list[Issue],
) -> dict[str, Any]:
    res = _common(f, "Observation")
    category = "laboratory" if f.kind is FindingKind.LAB else "vital-signs"
    res.update(
        {
            "status": "final",
            "category": [{"coding": [{"system": OBS_CATEGORY, "code": category}]}],
            "code": _codeable(f),
            "subject": patient_ref,
            "derivedFrom": [docref_ref],
        }
    )
    if f.effective_time:
        value, ext = _to_fhir_datetime(f.effective_time, tz, f.finding_id, issues)
        res["effectiveDateTime"] = value
        if ext:
            res["extension"].append(ext)
    else:
        issues.append(
            Issue(
                severity=Severity.WARNING,
                stage=Stage.MAPPING,
                code="observation_without_effective_time",
                message=f"Observation '{f.label}' has no effective time in the source.",
                finding_id=f.finding_id,
            )
        )
    if f.value is not None:
        qty: dict[str, Any] = {"value": f.value, "unit": f.unit or f.unit_ucum or ""}
        if f.unit_ucum:
            qty.update({"system": UCUM, "code": f.unit_ucum})
        if not qty["unit"]:
            del qty["unit"]
        res["valueQuantity"] = qty
        if f.unit and f.unit_ucum and f.unit != f.unit_ucum:
            res["extension"].append({"url": cz.EXT_ORIGINAL_UNIT, "valueString": f.unit})
    return res


def _condition(
    f: Finding,
    patient_ref: dict[str, Any],
    docref_ref: dict[str, Any],
    tz: str | None,
    issues: list[Issue],
) -> dict[str, Any]:
    res = _common(f, "Condition")
    negated = f.polarity is Polarity.NEGATED
    res.update(
        {
            "verificationStatus": {
                "coding": [{"system": COND_VERIFICATION, "code": "refuted" if negated else "confirmed"}]
            },
            "category": [{"coding": [{"system": COND_CATEGORY, "code": "encounter-diagnosis"}]}],
            "code": _codeable(f),
            "subject": patient_ref,
            "evidence": [{"detail": [docref_ref]}],
        }
    )
    if not negated:
        # A refuted condition has no clinical status.
        res["clinicalStatus"] = {"coding": [{"system": COND_CLINICAL, "code": "active"}]}
    if f.effective_time:
        value, ext = _to_fhir_datetime(f.effective_time, tz, f.finding_id, issues)
        res["recordedDate"] = value
        if ext:
            res["extension"].append(ext)
    return res


def _provenance(
    target_id: str,
    target_type: str,
    cits: list[Any],
    docref_id: str,
    recorded: str,
    tool: str,
    finding_id: str | None,
) -> MappedEntry:
    prov: dict[str, Any] = {
        "resourceType": "Provenance",
        "id": f"d2f-prov-{_short_hash(target_type + '/' + target_id, 24)}",
        "meta": {"tag": [cz.SOURCE_TAG]},
        "target": [{"reference": f"{target_type}/{target_id}"}],
        "recorded": recorded,
        "agent": [
            {
                "type": {"coding": [{"system": PROV_AGENT_TYPE, "code": "assembler"}]},
                "who": {"display": tool},
            }
        ],
        "entity": [
            {
                "role": "source",
                "what": {"reference": f"DocumentReference/{docref_id}"},
                "extension": [cz.citation_extension(c) for c in cits],
            }
        ],
    }
    if not cits:
        del prov["entity"][0]["extension"]
    return MappedEntry(
        prov,
        finding_id,
        depends_on=[f"{target_type}/{target_id}", f"DocumentReference/{docref_id}"],
    )
