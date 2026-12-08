"""doc2fhir-sofa: deterministic daily SOFA-1 (Sepsis-3) and SOFA-2 (2025) scoring engine."""

from __future__ import annotations

from doc2fhir_sofa.aggregator import (
    compute_sofa_from_bundle,
    compute_sofa_report,
)
from doc2fhir_sofa.models import (
    ALL_ORGANS,
    SOFA_NOTICE,
    SOFA_SCHEMA_VERSION,
    BaselineMode,
    DailySofa,
    EvidenceSource,
    OrganScore,
    OrganStatus,
    OrganSystem,
    SofaCitation,
    SofaDataSource,
    SofaEvidence,
    SofaGuideline,
    SofaIssue,
    SofaIssueSeverity,
    SofaPatient,
    SofaReport,
    SofaServerSource,
    SofaServerStatus,
)

__version__ = "0.1.0"

__all__ = [
    "ALL_ORGANS",
    "SOFA_NOTICE",
    "SOFA_SCHEMA_VERSION",
    "BaselineMode",
    "DailySofa",
    "EvidenceSource",
    "OrganScore",
    "OrganStatus",
    "OrganSystem",
    "SofaCitation",
    "SofaDataSource",
    "SofaEvidence",
    "SofaGuideline",
    "SofaIssue",
    "SofaIssueSeverity",
    "SofaPatient",
    "SofaReport",
    "SofaServerSource",
    "SofaServerStatus",
    "__version__",
    "compute_sofa_from_bundle",
    "compute_sofa_report",
]
