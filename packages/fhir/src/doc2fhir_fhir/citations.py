"""Citations on FHIR resources, so every resource can be tied back to the exact source text.

Each converted resource carries its citation in three places:
1. meta.source: a URI naming document, page and character span
   (urn:doc2fhir:document:<sha256>:page:<n>:chars:<start>-<end>). No '#' is used because HAPI appends
   '#<request-id>' to meta.source.
2. meta.tag: doc2fhir marker, extraction channel, grounding status, finding status (searchable with _tag).
3. An `evidence-citation` extension with document, page, char span, quote, word boxes, channel, grounding.
Plus a Provenance resource per converted resource, whose entity points at the DocumentReference of the
source PDF and repeats the citation extension.
"""

from __future__ import annotations

from typing import Any

from doc2fhir_contracts import Citation

CANONICAL_BASE = "https://doc2fhir.local/fhir"

EXT_CITATION = f"{CANONICAL_BASE}/StructureDefinition/evidence-citation"
EXT_STATED_TIME = f"{CANONICAL_BASE}/StructureDefinition/stated-effective-time"
EXT_ORIGINAL_UNIT = f"{CANONICAL_BASE}/StructureDefinition/original-unit"

TAG_SOURCE_SYSTEM = f"{CANONICAL_BASE}/CodeSystem/source-system"
TAG_CHANNEL = f"{CANONICAL_BASE}/CodeSystem/extraction-channel"
TAG_GROUNDING = f"{CANONICAL_BASE}/CodeSystem/grounding-status"
TAG_FINDING_STATUS = f"{CANONICAL_BASE}/CodeSystem/finding-status"

ID_FINDING = f"{CANONICAL_BASE}/identifier/finding-id"
ID_MRN = f"{CANONICAL_BASE}/identifier/mrn"
ID_DOCUMENT = f"{CANONICAL_BASE}/identifier/document-sha256"

SOURCE_TAG = {"system": TAG_SOURCE_SYSTEM, "code": "doc2fhir", "display": "Created by doc2fhir"}


def citation_uri(c: Citation) -> str:
    return f"urn:doc2fhir:document:{c.document_id}:page:{c.page}:chars:{c.char_start}-{c.char_end}"


def citation_extension(c: Citation) -> dict[str, Any]:
    subs: list[dict[str, Any]] = [
        {"url": "document", "valueString": c.document_id},
        {"url": "page", "valuePositiveInt": c.page},
        {"url": "charStart", "valueInteger": c.char_start},
        {"url": "charEnd", "valueInteger": c.char_end},
        {"url": "quote", "valueString": c.quote},
        {"url": "channel", "valueCode": c.channel.value},
        {"url": "groundingStatus", "valueCode": c.grounding_status.value},
        {"url": "groundingScore", "valueDecimal": c.grounding_score},
    ]
    subs.extend(
        {"url": "bbox", "valueString": f"{b.x0:.5f},{b.y0:.5f},{b.x1:.5f},{b.y1:.5f}"} for b in c.bboxes
    )
    return {"url": EXT_CITATION, "extension": subs}


def citation_meta(citations: list[Citation], *, finding_status: str | None = None) -> dict[str, Any]:
    primary = citations[0]
    tags: list[dict[str, Any]] = [
        SOURCE_TAG,
        {"system": TAG_CHANNEL, "code": primary.channel.value},
        {"system": TAG_GROUNDING, "code": primary.grounding_status.value},
    ]
    if finding_status:
        tags.append({"system": TAG_FINDING_STATUS, "code": finding_status})
    return {"source": citation_uri(primary), "tag": tags}
