"""Immutable Pydantic v2 data contracts for deterministic daily SOFA reports."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SOFA_SCHEMA_VERSION = "1.0.0"

SOFA_NOTICE = (
    "Computed deterministically from coded FHIR R4 resources with zero LLM involvement. "
    "SOFA is a descriptive organ-dysfunction severity score (not an individual diagnostic or prognostic "
    "decision tool). Unmeasured organ domains contribute 0 to total_score per ESICM/SCCM convention and "
    "are always disclosed via measured_domains, missing_domains, and min/max possible totals."
)

SofaGuideline = Literal["sofa-1996-sepsis3", "sofa-2-2025"]
BaselineMode = Literal["first_day", "zero"]
SofaDataSource = Literal["combined", "server", "bundle"]
OrganSystem = Literal["respiration", "coagulation", "liver", "cardiovascular", "cns", "renal"]
OrganStatus = Literal["measured", "missing", "insufficient_data"]
SofaServerStatus = Literal["ok", "disabled", "not_queried", "patient_not_on_server", "unavailable"]
SofaIssueSeverity = Literal["info", "warning", "error"]
EvidenceSource = Literal["run", "fhir_server", "bundle"]

ALL_ORGANS: tuple[OrganSystem, ...] = (
    "respiration",
    "coagulation",
    "liver",
    "cardiovascular",
    "cns",
    "renal",
)


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SofaCitation(_Model):
    """Source document citation carried over from a FHIR resource's evidence-citation extension."""

    document_id: str | None = None
    page: int | None = Field(default=None, ge=1)
    quote: str | None = None
    bboxes: list[list[float]] = Field(default_factory=list)


class SofaEvidence(_Model):
    """Exact FHIR resource and clinical measurement driving a single organ subscore."""

    resource_id: str
    resource_type: str
    metric: str
    value: float | str | None = None
    unit: str | None = None
    normalized_value: float | None = None
    normalized_unit: str | None = None
    timestamp: str | None = None
    source: EvidenceSource = "fhir_server"
    finding_id: str | None = None
    derived: bool = False
    citations: list[SofaCitation] = Field(default_factory=list)


class OrganScore(_Model):
    """Subscore (0-4) and provenance for one SOFA organ system on a single day."""

    organ: OrganSystem
    display_name: str
    score: int | None = Field(default=None, ge=0, le=4)
    status: OrganStatus
    reason: str | None = None
    evidence: list[SofaEvidence] = Field(default_factory=list)


class SofaIssue(_Model):
    """Clinical or data-completeness flag raised during SOFA computation (ADR 0003)."""

    severity: SofaIssueSeverity = "warning"
    code: str
    message: str
    date: str | None = None
    organ: OrganSystem | None = None
    resource: str | None = None


class DailySofa(_Model):
    """Computed SOFA score and 6-organ breakdown for one calendar day (YYYY-MM-DD)."""

    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    total_score: int = Field(ge=0, le=24)
    min_possible_total: int = Field(ge=0, le=24)
    max_possible_total: int = Field(ge=0, le=24)
    measured_domains: int = Field(ge=0, le=6)
    missing_domains: list[OrganSystem] = Field(default_factory=list)
    delta_from_baseline: int | None = None
    sepsis3_alert: bool = False
    partial_data: bool = False
    organs: dict[OrganSystem, OrganScore]


class SofaPatient(_Model):
    """Patient identity associated with the SOFA report."""

    id: str
    mrn: str | None = None
    name: str | None = None
    birth_date: str | None = None


class SofaServerSource(_Model):
    """Read-only FHIR server status for the SOFA report."""

    status: SofaServerStatus
    base_url: str | None = None
    resources: int = Field(default=0, ge=0)
    truncated: bool = False
    error: str | None = None
    fetched_at: str | None = None


class SofaReport(_Model):
    """Top-level deterministic daily SOFA report."""

    schema_version: str = SOFA_SCHEMA_VERSION
    guideline: SofaGuideline
    baseline_mode: BaselineMode
    baseline_score: int | None = Field(default=None, ge=0, le=24)
    source_mode: SofaDataSource
    allow_spo2_fallback: bool = False
    assume_room_air_fio2: bool = False
    computed_at: str
    patient: SofaPatient | None = None
    fhir_server: SofaServerSource
    days: list[DailySofa] = Field(default_factory=list)
    max_total_score: int | None = Field(default=None, ge=0, le=24)
    any_sepsis3_alert: bool = False
    issues: list[SofaIssue] = Field(default_factory=list)
    notice: str = SOFA_NOTICE
