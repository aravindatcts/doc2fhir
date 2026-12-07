"""Explicit Pydantic API response schemas for OpenAPI generation and runtime validation."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from doc2fhir_api.application.ports import RunRecord, RunStatus
from doc2fhir_api.application.runs_service import RunDetail


class HealthResponse(BaseModel):
    status: str


class ErrorResponse(BaseModel):
    detail: str


class RunSummaryResponse(BaseModel):
    run_id: str
    filename: str
    status: RunStatus
    message: str
    error: str | None = None
    page_count: int | None = None
    findings_count: int | None = None
    created_at: str
    updated_at: str
    pdf_url: str


class RunDetailResponse(RunSummaryResponse):
    findings: dict[str, Any] | None = None
    bundle: dict[str, Any] | None = None
    conversion_report: dict[str, Any] | None = None


class RunListResponse(BaseModel):
    runs: list[RunSummaryResponse]


def to_run_summary(rec: RunRecord) -> RunSummaryResponse:
    return RunSummaryResponse(
        run_id=rec.run_id,
        filename=rec.filename,
        status=rec.status,
        message=rec.message,
        error=rec.error,
        page_count=rec.page_count,
        findings_count=rec.findings_count,
        created_at=rec.created_at,
        updated_at=rec.updated_at,
        pdf_url=f"/api/runs/{rec.run_id}/pdf",
    )


def to_run_detail(detail: RunDetail) -> RunDetailResponse:
    base = to_run_summary(detail.record)
    return RunDetailResponse(
        **base.model_dump(),
        findings=detail.findings,
        bundle=detail.bundle,
        conversion_report=detail.conversion_report,
    )
