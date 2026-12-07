"""HTTP contract for review decisions and offline FHIR export."""

from __future__ import annotations

from typing import Annotated, Any

from doc2fhir_contracts import ConversionReport
from fastapi import APIRouter
from pydantic import BaseModel, Field, StringConstraints

from doc2fhir_api.application.review_service import ReviewDisposition, ReviewService, ReviewState
from doc2fhir_api.presentation.routes_runs import RunIdParam
from doc2fhir_api.presentation.schemas import ErrorResponse


class ReviewRevision(BaseModel):
    findings_revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    revision: int = Field(ge=0)


class ReviewChange(ReviewRevision):
    decision: ReviewDisposition
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class ReviewedExport(ReviewRevision):
    bundle: dict[str, Any]
    conversion_report: ConversionReport


def build_review_router(review: ReviewService) -> APIRouter:
    router = APIRouter(
        tags=["review"], responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}}
    )

    @router.get("/api/runs/{run_id}/review", response_model=ReviewState)
    def get_review(run_id: RunIdParam) -> ReviewState:
        return review.get(run_id)

    @router.put(
        "/api/runs/{run_id}/review/{finding_id}",
        response_model=ReviewState,
        responses={400: {"model": ErrorResponse}},
    )
    def decide(run_id: RunIdParam, finding_id: str, change: ReviewChange) -> ReviewState:
        return review.decide(
            run_id, change.findings_revision, change.revision, finding_id, change.decision, change.reason
        )

    @router.post("/api/runs/{run_id}/review/export", response_model=ReviewedExport)
    def export(run_id: RunIdParam, current: ReviewRevision) -> ReviewedExport:
        bundle, report = review.export(run_id, current.findings_revision, current.revision)
        return ReviewedExport(**current.model_dump(), bundle=bundle, conversion_report=report)

    return router
