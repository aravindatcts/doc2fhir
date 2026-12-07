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
import re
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
SNOMED = "http://snomed.info/sct"

SUPPORTED_KINDS = {
    FindingKind.LAB,
    FindingKind.VITAL,
    FindingKind.DIAGNOSIS,
    FindingKind.MEDICATION,
    FindingKind.PROCEDURE,
}
RESOURCE_TYPE = {
    FindingKind.LAB: "Observation",
    FindingKind.VITAL: "Observation",
    FindingKind.DIAGNOSIS: "Condition",
    FindingKind.MEDICATION: "MedicationAdministration",
    FindingKind.PROCEDURE: "Procedure",
    FindingKind.ENCOUNTER: "Encounter",
}
V3_ACT = "http://terminology.hl7.org/CodeSystem/v3-ActCode"
V3_NULL = "http://terminology.hl7.org/CodeSystem/v3-NullFlavor"
# Encounter events that start a stay at a location; "transfer_out" ends one, "discharge" ends the encounter.
_LOCATION_STARTS = ("arrival", "admission", "transfer")

# Administration status as written (MAR column, or the LLM's grounded status) -> FHIR status.
# Anything else (held, discontinued, due, ordered...) is never converted as an administration.
ADMINISTERED = {"given": "completed", "started": "in-progress", "rate change": "in-progress"}

# Route as written -> SNOMED CT route of administration. An unknown route is kept as text only.
ROUTES: dict[str, tuple[str, str]] = {
    "iv": ("47625008", "Intravenous route"),
    "po": ("26643006", "Oral route"),
    "sq": ("34206005", "Subcutaneous route"),
    "sc": ("34206005", "Subcutaneous route"),
    "subcut": ("34206005", "Subcutaneous route"),
    "im": ("78421000", "Intramuscular route"),
}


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


def map_findings(
    doc: FindingsDocument, *, assume_timezone: str | None = None, emit_refuted_conditions: bool = False
) -> MappingResult:
    """Accepted, coded findings -> FHIR resources; everything else is skipped with a reason.

    A negated diagnosis ("No evidence of acute kidney injury") is skipped as `negated_mention` by default:
    viewers and plain `Condition?patient=` searches often ignore verificationStatus, so a refuted Condition
    reads as a diagnosis the patient does not have. `emit_refuted_conditions=True` emits it as
    verificationStatus=refuted instead (decision 0003)."""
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

    # --- the encounter: all accepted encounter events of the document become one Encounter -------------
    encounter_events = [
        f for f in doc.findings if f.kind is FindingKind.ENCOUNTER and f.status is FindingStatus.ACCEPTED
    ]
    if encounter_events:
        ids = sorted(
            {f.attributes["encounter_id"] for f in encounter_events if f.attributes.get("encounter_id")}
        )
        if len(ids) > 1:
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    stage=Stage.MAPPING,
                    code="multiple_encounter_ids_in_document",
                    message=f"The document states several encounters ({', '.join(ids)}); none is converted.",
                )
            )
            skipped.extend(_skip(f, "multiple_encounter_ids_in_document") for f in encounter_events)
        else:
            enc = _encounter(
                encounter_events,
                ids[0] if ids else None,
                src.document_id,
                patient_ref,
                assume_timezone,
                issues,
            )
            entries.append(
                MappedEntry(enc, encounter_events[0].finding_id, depends_on=[f"Patient/{patient_id}"])
            )
            # one Provenance per event, so every event is reported as converted with its own citations
            entries.extend(
                _provenance(
                    enc["id"],
                    "Encounter",
                    f.citations,
                    docref_id,
                    doc.extracted_at,
                    tool,
                    f.finding_id,
                    id_key=f.finding_id,
                )
                for f in encounter_events
            )

    # --- findings ---------------------------------------------------------------------------------
    for f in doc.findings:
        if f.kind is FindingKind.ENCOUNTER and f.status is FindingStatus.ACCEPTED:
            continue  # converted above, as part of the Encounter
        if f.status is not FindingStatus.ACCEPTED:
            skipped.append(_skip(f, f"finding_status:{f.status.value}:{f.status_reason or ''}".rstrip(":")))
            continue
        if f.kind not in SUPPORTED_KINDS:
            skipped.append(_skip(f, f"unsupported_kind:{f.kind.value}"))
            continue
        if f.kind is FindingKind.DIAGNOSIS and f.polarity is Polarity.NEGATED and not emit_refuted_conditions:
            skipped.append(_skip(f, "negated_mention"))
            continue
        if f.code is None:
            skipped.append(_skip(f, "no_code"))
            continue
        if f.kind is FindingKind.MEDICATION:
            word = _administration_word(f)
            if word not in ADMINISTERED:
                skipped.append(_skip(f, f"medication_not_administered:{word or 'unknown'}"))
                continue
            if not f.effective_time:
                # MedicationAdministration.effective[x] is required: no stated time, no resource.
                skipped.append(_skip(f, "medication_administration_without_time"))
                continue
            res = _medication_administration(f, patient_ref, docref_ref, assume_timezone, issues)
        elif f.kind is FindingKind.PROCEDURE:
            word = (f.attributes.get("status") or "").strip().lower()
            if word != "performed":
                # planned, ordered, canceled...: not a procedure that happened
                skipped.append(_skip(f, f"procedure_not_performed:{word or 'unknown'}"))
                continue
            res = _procedure(f, patient_ref, docref_ref, assume_timezone, issues)
        elif f.kind in (FindingKind.LAB, FindingKind.VITAL):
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
        resource_type=RESOURCE_TYPE.get(f.kind, "Basic"),
        local_id=f"finding/{f.finding_id}",
        finding_id=f.finding_id,
        status=ResourceOutcomeStatus.SKIPPED,
        reason=reason,
    )


def _common(f: Finding, resource_type: str) -> dict[str, Any]:
    return {
        "resourceType": resource_type,
        "id": f"d2f-{f.finding_id}",
        "meta": cz.citation_meta(
            f.citations,
            finding_status=f.status.value,
            reconciliation_status=f.reconciliation_status.value,
            effective_time_source=f.attributes.get("effective_time_source"),
        ),
        "extension": [cz.citation_extension(c) for c in f.citations],
        "identifier": [{"system": cz.ID_FINDING, "value": f.finding_id}],
    }


def _codeable(f: Finding) -> dict[str, Any]:
    if f.code is None:
        raise ValueError(f"Finding {f.finding_id} is missing a required code.")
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
        _printed_interpretation(res, f, qty)
    return res


# Abnormal flags as printed on a lab report -> v3 ObservationInterpretation. Only printed flags are used:
# nothing is computed from catalog ranges.
INTERPRETATION = {
    "H": ("H", "High"),
    "L": ("L", "Low"),
    "HH": ("HH", "Critical high"),
    "LL": ("LL", "Critical low"),
    "A": ("A", "Abnormal"),
}
OBS_INTERPRETATION = "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation"


def _printed_interpretation(res: dict[str, Any], f: Finding, qty: dict[str, Any]) -> None:
    """Observation.interpretation and .referenceRange, only from what the report prints next to the result.
    The printed range is in the result's own unit (same row)."""
    flag = f.attributes.get("interpretation")
    if flag in INTERPRETATION:
        code, display = INTERPRETATION[flag]
        res["interpretation"] = [
            {"coding": [{"system": OBS_INTERPRETATION, "code": code, "display": display}], "text": flag}
        ]
    rng = f.attributes.get("reference_range")
    if rng and "-" in rng:
        lo, _, hi = rng.partition("-")
        bound = {k: v for k, v in qty.items() if k != "value"}
        res["referenceRange"] = [
            {
                "low": {**bound, "value": float(lo)},
                "high": {**bound, "value": float(hi)},
                "text": f.attributes.get("reference_range_text", rng),
            }
        ]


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


def _procedure(
    f: Finding,
    patient_ref: dict[str, Any],
    docref_ref: dict[str, Any],
    tz: str | None,
    issues: list[Issue],
) -> dict[str, Any]:
    """A procedure stated as performed. No outcome, body site or performer is filled in from elsewhere."""
    res = _common(f, "Procedure")
    res.update({"status": "completed", "code": _codeable(f), "subject": patient_ref, "report": [docref_ref]})
    if f.effective_time:
        value, ext = _to_fhir_datetime(f.effective_time, tz, f.finding_id, issues)
        res["performedDateTime"] = value
        if ext:
            res["extension"].append(ext)
    return res


def _stated(
    target: dict[str, Any], key: str, when: str, tz: str | None, f: Finding, issues: list[Issue]
) -> None:
    """target[key] = the FHIR dateTime; a stated time without a zone goes on the primitive's own extension."""
    value, ext = _to_fhir_datetime(when, tz, f.finding_id, issues)
    target[key] = value
    if ext:
        target[f"_{key}"] = {"extension": [ext]}


def _encounter(
    events: list[Finding],
    encounter_id: str | None,
    document_id: str,
    patient_ref: dict[str, Any],
    tz: str | None,
    issues: list[Issue],
) -> dict[str, Any]:
    """One Encounter from the stated events, as written. A stay at a location ends only where an end is stated
    ("ICU transfer out"); the encounter is finished only if a discharge is stated. Nothing is inferred from
    the next move."""
    events = sorted(events, key=lambda f: (f.effective_time or "", f.citations[0].char_start))
    cits = [c for f in events for c in f.citations]
    kinds = {f.attributes.get("event") for f in events}
    res: dict[str, Any] = {
        "resourceType": "Encounter",
        "id": f"d2f-enc-{_short_hash(document_id + '|' + (encounter_id or ''), 24)}",
        "meta": cz.citation_meta(
            cits,
            finding_status=FindingStatus.ACCEPTED.value,
            reconciliation_status=events[0].reconciliation_status.value,
            effective_time_source="stated",
        ),
        "extension": [cz.citation_extension(c) for c in cits],
        "identifier": [{"system": cz.ID_FINDING, "value": f.finding_id} for f in events],
        "status": "finished" if "discharge" in kinds else "unknown",
        "subject": patient_ref,
    }
    if encounter_id:
        res["identifier"].insert(0, {"system": cz.ID_ENCOUNTER, "value": encounter_id})
    if "admission" in kinds:
        res["class"] = {"system": V3_ACT, "code": "IMP", "display": "inpatient encounter"}
    elif "arrival" in kinds:
        res["class"] = {"system": V3_ACT, "code": "EMER", "display": "emergency"}
    else:
        res["class"] = {"system": V3_NULL, "code": "UNK", "display": "unknown"}

    period: dict[str, Any] = {}
    start = next((f for f in events if f.attributes.get("event") in ("arrival", "admission")), None)
    if start and start.effective_time:
        _stated(period, "start", start.effective_time, tz, start, issues)
    discharge = next((f for f in events if f.attributes.get("event") == "discharge"), None)
    if discharge and discharge.effective_time:
        _stated(period, "end", discharge.effective_time, tz, discharge, issues)
    if period:
        res["period"] = period

    locations: list[dict[str, Any]] = []
    for f in events:
        event, where = f.attributes.get("event"), f.attributes.get("location")
        if not f.effective_time or not where:
            continue
        if event in _LOCATION_STARTS:
            p: dict[str, Any] = {}
            _stated(p, "start", f.effective_time, tz, f, issues)
            locations.append(
                {
                    "extension": [cz.citation_extension(c) for c in f.citations],
                    "location": {"display": where},
                    "period": p,
                    "_stated_start": f.effective_time,  # removed below
                }
            )
        elif event == "transfer_out":
            # the stay this ends: the latest one started before it, at a location named as written
            word = re.compile(rf"(?<![A-Za-z]){re.escape(where)}(?![A-Za-z])", re.I)
            open_stay = next(
                (
                    loc
                    for loc in reversed(locations)
                    if "end" not in loc["period"]
                    and loc["_stated_start"] <= f.effective_time
                    and word.search(loc["location"]["display"])
                ),
                None,
            )
            if open_stay is None:
                issues.append(
                    Issue(
                        severity=Severity.INFO,
                        stage=Stage.MAPPING,
                        code="transfer_out_without_matching_location",
                        message=f"'{f.label}' names no location stay started before it; no stay end is set.",
                        finding_id=f.finding_id,
                    )
                )
                continue
            _stated(open_stay["period"], "end", f.effective_time, tz, f, issues)
            open_stay["extension"].extend(cz.citation_extension(c) for c in f.citations)
    for loc in locations:
        del loc["_stated_start"]
    if locations:
        res["location"] = locations
    return res


def _administration_word(f: Finding) -> str:
    return (f.attributes.get("mar_status") or f.attributes.get("status") or "").strip().lower()


def _medication_administration(
    f: Finding,
    patient_ref: dict[str, Any],
    docref_ref: dict[str, Any],
    tz: str | None,
    issues: list[Issue],
) -> dict[str, Any]:
    """A dose given (or an infusion started / re-rated), as stated. Dose, rate and route are as written."""
    if f.effective_time is None:
        raise ValueError(f"Medication finding {f.finding_id} is missing effective_time.")
    res = _common(f, "MedicationAdministration")
    value, ext = _to_fhir_datetime(f.effective_time, tz, f.finding_id, issues)
    res.update(
        {
            "status": ADMINISTERED[_administration_word(f)],
            "medicationCodeableConcept": _codeable(f),
            "subject": patient_ref,
            "effectiveDateTime": value,
            "supportingInformation": [docref_ref],
        }
    )
    if ext:
        res["extension"].append(ext)
    route = f.attributes.get("route")
    dose_text = f.attributes.get("dose_text") or (f"{f.value_text} {f.unit}" if f.value_text else None)
    dosage: dict[str, Any] = {"text": " ".join(x for x in (dose_text, route) if x) or f.label}
    if route:
        coded = ROUTES.get(route.strip().lower())
        dosage["route"] = (
            {"coding": [{"system": SNOMED, "code": coded[0], "display": coded[1]}], "text": route}
            if coded
            else {"text": route}
        )
    if f.value is not None:
        qty: dict[str, Any] = {"value": f.value}
        if f.unit:
            qty["unit"] = f.unit
        if f.unit_ucum:
            qty.update({"system": UCUM, "code": f.unit_ucum})
        # a per-time unit is an infusion rate, also when it has no UCUM code ("units/h")
        is_rate = (f.unit_ucum or f.unit or "").replace(" ", "").lower().endswith(("/min", "/h", "/hr"))
        dosage["rateQuantity" if is_rate else "dose"] = qty
    res["dosage"] = dosage
    return res


def _provenance(
    target_id: str,
    target_type: str,
    cits: list[Any],
    docref_id: str,
    recorded: str,
    tool: str,
    finding_id: str | None,
    *,
    id_key: str | None = None,  # for several Provenances of one target (the Encounter's events)
) -> MappedEntry:
    key = target_type + "/" + target_id + (f"|{id_key}" if id_key else "")
    prov: dict[str, Any] = {
        "resourceType": "Provenance",
        "id": f"d2f-prov-{_short_hash(key, 24)}",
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
