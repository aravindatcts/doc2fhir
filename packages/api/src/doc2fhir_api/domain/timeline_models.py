"""Domain/DTO models and constants for patient clinical timelines."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field

TimePrecision = Literal["year", "month", "date", "local_datetime", "datetime"]
Category = Literal[
    "lab",
    "vital",
    "observation",
    "condition",
    "encounter",
    "procedure",
    "medication",
    "report",
    "immunization",
    "allergy",
    "other",
]
ServerStatus = Literal["ok", "disabled", "not_queried", "patient_not_on_server", "unavailable"]
Source = Literal["run", "fhir_server"]
Flag = Literal["high", "low", "abnormal"]
FlagBasis = Literal["printed", "range"]

# Not events: the patient goes in the header; the document and provenance are bookkeeping.
NOT_EVENTS = {"Patient", "DocumentReference", "Provenance", "Bundle", "OperationOutcome"}

# Clinical types read from the FHIR server for the patient.
SERVER_TYPES = (
    "Observation",
    "Condition",
    "Encounter",
    "Procedure",
    "MedicationRequest",
    "MedicationAdministration",
    "MedicationStatement",
    "DiagnosticReport",
    "Immunization",
    "AllergyIntolerance",
)

LOCATION_MARK = "#location-"


class CodeRef(BaseModel):
    system: str | None = None
    code: str | None = None
    display: str | None = None


class TimelineCitation(BaseModel):
    document_id: str | None = None
    page: int | None = None
    char_start: int | None = None
    char_end: int | None = None
    quote: str | None = None
    channel: str | None = None
    grounding_status: str | None = None
    bboxes: list[list[float]] = Field(default_factory=list)


class ReferenceRange(BaseModel):
    low: float | None = None
    high: float | None = None
    unit: str | None = None
    text: str | None = None


class TimelineEvent(BaseModel):
    id: str
    resource_type: str
    category: Category
    label: str
    code: CodeRef | None = None
    value: float | str | None = None
    unit: str | None = None
    unit_code: str | None = None
    status: str | None = None
    interpretation: str | None = None
    reference_range: ReferenceRange | None = None
    flag: Flag | None = None
    flag_basis: FlagBasis | None = None
    time: str | None = None
    end: str | None = None
    time_precision: TimePrecision | None = None
    time_field: str | None = None
    time_source: str | None = None
    sources: list[Source]
    finding_id: str | None = None
    citations: list[TimelineCitation] = Field(default_factory=list)
    cited: bool = False


class UndatedEvent(TimelineEvent):
    reason: str


class SupersededEvent(TimelineEvent):
    reason: str


class ReviewEvent(TimelineEvent):
    """A finding kept for review: not FHIR, not on the timeline or in a trend, shown apart with its reason."""

    reason: str


class TimelineDay(BaseModel):
    date: str
    precision: Literal["year", "month", "date"]
    events: list[TimelineEvent]


class SeriesPoint(BaseModel):
    time: str
    time_precision: TimePrecision
    value: float
    event_id: str
    flag: Flag | None = None
    flag_basis: FlagBasis | None = None
    original_value: float | None = None
    original_unit: str | None = None


class TimelineSeries(BaseModel):
    key: str
    label: str
    unit: str | None
    points: list[SeriesPoint]
    reference_range: ReferenceRange | None = None
    converted_from: list[str] = Field(default_factory=list)


class SpanMark(BaseModel):
    time: str
    time_precision: TimePrecision
    event_id: str


class TimelineSpan(BaseModel):
    key: str
    kind: Literal["condition", "medication", "location", "review"]
    label: str
    code: CodeRef | None = None
    status: str | None = None
    start: str
    start_precision: TimePrecision
    end: str | None = None
    end_precision: TimePrecision | None = None
    end_stated: bool = False
    basis: Literal["mentions", "stated_period", "marks"]
    count: int
    marks: list[SpanMark]
    pages: list[int]


class TimelineIssue(BaseModel):
    code: str
    message: str
    resource: str | None = None


class TimelinePatient(BaseModel):
    id: str
    mrn: str | None = None
    name: str | None = None
    birth_date: str | None = None


class RunSource(BaseModel):
    resources: int


class ServerSource(BaseModel):
    status: ServerStatus
    base_url: str | None = None
    resources: int = 0
    truncated: bool = False
    error: str | None = None
    fetched_at: str | None = None
    cached: bool = False


class TimelineSources(BaseModel):
    run: RunSource
    fhir_server: ServerSource


class TimelineRange(BaseModel):
    start: str | None = None
    end: str | None = None


class RunRef(BaseModel):
    run_id: str
    filename: str | None = None
    document_id: str | None = None
    created_at: str | None = None


class TimelineResponse(BaseModel):
    run_id: str
    patient: TimelinePatient | None
    sources: TimelineSources
    range: TimelineRange
    days: list[TimelineDay]
    series: list[TimelineSeries]
    undated: list[UndatedEvent]
    superseded: list[SupersededEvent]
    review: list[ReviewEvent] = Field(default_factory=list)
    spans: list[TimelineSpan]
    issues: list[TimelineIssue]
    runs: list[RunRef] = Field(default_factory=list)


@dataclass
class ServerSnapshot:
    """What the FHIR server returned for the patient (built by the FHIR read adapter)."""

    status: ServerStatus
    base_url: str | None = None
    resources: list[dict[str, Any]] = field(default_factory=list)
    truncated: bool = False
    error: str | None = None
    issues: list[TimelineIssue] = field(default_factory=list)
    fetched_at: str | None = None
    cached: bool = False


@dataclass
class RunInput:
    run_id: str
    created_at: str
    bundle: dict[str, Any]
    findings: dict[str, Any] | None = None
    filename: str | None = None
