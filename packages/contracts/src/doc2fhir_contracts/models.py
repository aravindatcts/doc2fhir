"""Versioned data contracts shared by doc2fhir-extract and doc2fhir-fhir.

findings.json (FindingsDocument) is produced by the extract package and consumed by the fhir package.
conversion-report.json (ConversionReport) is produced by the fhir package.

Every finding carries one or more Citations. A citation ties the finding back to the exact source:
document (SHA-256), page, character span in that page's text, the quoted text, and the word boxes on the
page. The fhir package copies citations into each FHIR resource so a resource can always be traced back.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator

FINDINGS_SCHEMA_VERSION = "1.0.0"
CONVERSION_REPORT_SCHEMA_VERSION = "1.0.0"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --------------------------------------------------------------------------- enums


class Channel(StrEnum):
    """Which extraction channel produced a finding."""

    RULES = "rules"
    LLM = "llm"


class GroundingStatus(StrEnum):
    """How the cited text was located in the source page text."""

    EXACT = "exact"
    NORMALIZED = "normalized"  # matched after whitespace/case normalization
    FUZZY = "fuzzy"  # approximate match; never auto-accepted
    NOT_FOUND = "not_found"  # not in the source: treated as a hallucination


class FindingKind(StrEnum):
    LAB = "lab"
    VITAL = "vital"
    DIAGNOSIS = "diagnosis"
    MEDICATION = "medication"
    PROCEDURE = "procedure"


class Polarity(StrEnum):
    AFFIRMED = "affirmed"
    NEGATED = "negated"


class Experiencer(StrEnum):
    PATIENT = "patient"
    FAMILY = "family"
    OTHER = "other"


class Certainty(StrEnum):
    CERTAIN = "certain"
    SUSPECTED = "suspected"
    HYPOTHETICAL = "hypothetical"


class ReconciliationStatus(StrEnum):
    """Agreement between the rules channel and the LLM channel."""

    CONFIRMED_BOTH = "confirmed_both"
    LLM_ONLY_GROUNDED = "llm_only_grounded"
    LLM_UNGROUNDED = "llm_ungrounded"
    RULES_ONLY = "rules_only"
    CONFLICT = "conflict"
    NOT_RECONCILED = "not_reconciled"  # only one channel ran


class FindingStatus(StrEnum):
    """Disposition used by downstream converters: only ACCEPTED findings become FHIR resources."""

    ACCEPTED = "accepted"
    NEEDS_REVIEW = "needs_review"
    REJECTED = "rejected"


class Severity(StrEnum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


class Stage(StrEnum):
    INGEST = "ingest"
    OCR = "ocr"
    EXTRACT = "extract"
    GROUNDING = "grounding"
    RECONCILE = "reconcile"
    MAPPING = "mapping"
    VALIDATION = "validation"
    LOAD = "load"


# --------------------------------------------------------------------------- building blocks


class BBox(_Model):
    """Box on a page, normalized to [0, 1], origin top-left.

    (x0, y0) is the top-left corner and (x1, y1) the bottom-right corner.
    """

    x0: float = Field(ge=0.0, le=1.0)
    y0: float = Field(ge=0.0, le=1.0)
    x1: float = Field(ge=0.0, le=1.0)
    y1: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _ordered(self) -> BBox:
        if self.x1 < self.x0 or self.y1 < self.y0:
            raise ValueError("bbox corners must satisfy x0 <= x1 and y0 <= y1")
        return self


class Citation(_Model):
    """Where a finding comes from. Character offsets index into that page's text (PageText.text)."""

    document_id: str = Field(pattern=r"^[0-9a-f]{64}$", description="SHA-256 of the source file")
    page: int = Field(ge=1)
    char_start: int = Field(ge=0)
    char_end: int = Field(ge=0)
    quote: str = Field(min_length=1, description="Exact page text between char_start and char_end")
    bboxes: list[BBox] = Field(default_factory=list, description="Word boxes covering the quote")
    channel: Channel
    grounding_status: GroundingStatus
    grounding_score: float = Field(ge=0.0, le=1.0, default=1.0)

    @model_validator(mode="after")
    def _span(self) -> Citation:
        if self.char_end <= self.char_start:
            raise ValueError("char_end must be greater than char_start")
        return self


class Coding(_Model):
    system: str
    code: str
    display: str | None = None


class Issue(_Model):
    severity: Severity
    stage: Stage
    code: str = Field(description="Stable machine-readable code, e.g. 'missing_effective_time'")
    message: str
    finding_id: str | None = None
    page: int | None = None


# --------------------------------------------------------------------------- findings.json


class SourceDocument(_Model):
    document_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    filename: str
    media_type: str = "application/pdf"
    page_count: int = Field(ge=0)
    size_bytes: int = Field(ge=0)


class PatientContext(_Model):
    """Patient identity as stated in the document, with citations. Synthetic data only."""

    mrn: str | None = None
    name: str | None = None
    birth_date: str | None = Field(default=None, description="ISO date YYYY-MM-DD")
    citations: list[Citation] = Field(default_factory=list)


class Finding(_Model):
    finding_id: str = Field(description="Deterministic id: same document + span + kind -> same id")
    kind: FindingKind
    label: str = Field(description="Concept as written in the document, e.g. 'Lactate'")
    code: Coding | None = None
    value: float | None = None
    value_text: str | None = Field(default=None, description="Value exactly as written, e.g. '4.2'")
    unit: str | None = Field(default=None, description="Unit as written, e.g. 'mmol/L'")
    unit_ucum: str | None = None
    effective_time: str | None = Field(default=None, description="ISO 8601 date-time as stated, if any")
    polarity: Polarity = Polarity.AFFIRMED
    experiencer: Experiencer = Experiencer.PATIENT
    certainty: Certainty = Certainty.CERTAIN
    citations: list[Citation] = Field(min_length=1)
    reconciliation_status: ReconciliationStatus = ReconciliationStatus.NOT_RECONCILED
    status: FindingStatus
    status_reason: str | None = None


class Tool(_Model):
    name: str
    version: str


class Extractor(_Model):
    name: str
    version: str
    channels: list[Channel]


class FindingsDocument(_Model):
    schema_version: str = FINDINGS_SCHEMA_VERSION
    extractor: Extractor
    extracted_at: str = Field(description="ISO 8601 UTC timestamp of the extraction run")
    source: SourceDocument
    patient: PatientContext | None = None
    findings: list[Finding] = Field(default_factory=list)
    issues: list[Issue] = Field(default_factory=list)


# --------------------------------------------------------------------------- conversion-report.json


class ResourceOutcomeStatus(StrEnum):
    CREATED = "created"
    UPDATED = "updated"  # resource id already existed; written again (servers keep the version if unchanged)
    CONVERTED = "converted"  # converted (and validated if requested) but not loaded
    HELD_BACK = "held_back"  # failed validation or depends on a held-back resource; not loaded
    SKIPPED = "skipped"  # finding not converted (not accepted, unsupported kind, ...)
    FAILED = "failed"  # server rejected it during load


class ValidationMessage(_Model):
    severity: str  # FHIR OperationOutcome severity: fatal | error | warning | information
    code: str
    diagnostics: str
    location: list[str] = Field(default_factory=list)


class ResourceOutcome(_Model):
    resource_type: str
    local_id: str = Field(description="fullUrl inside the generated bundle (urn:uuid:...)")
    finding_id: str | None = None
    status: ResourceOutcomeStatus
    reason: str | None = None
    server_location: str | None = Field(default=None, description="e.g. Observation/123/_history/1")
    validation: list[ValidationMessage] = Field(default_factory=list)


class ConversionSummary(_Model):
    findings_total: int
    findings_converted: int
    findings_skipped: int
    resources_total: int
    resources_held_back: int
    resources_loaded: int
    validation_errors: int
    validation_warnings: int


class ConversionReport(_Model):
    schema_version: str = CONVERSION_REPORT_SCHEMA_VERSION
    converter: Tool
    converted_at: str
    document_id: str
    server: str | None = None
    validated: bool
    loaded: bool
    outcomes: list[ResourceOutcome] = Field(default_factory=list)
    issues: list[Issue] = Field(default_factory=list)
    summary: ConversionSummary
