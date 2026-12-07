"""Clinical-course summary router (ADR 0008)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path

from doc2fhir_api.application.summary_service import SummaryService
from doc2fhir_api.domain.summary_verifier import ClinicalSummary
from doc2fhir_api.presentation.schemas import ErrorResponse

RunIdParam = Annotated[str, Path(min_length=1, max_length=128)]


def build_summary_router(summaries: SummaryService) -> APIRouter:
    router = APIRouter(tags=["summary"])

    @router.get(
        "/api/runs/{run_id}/summary",
        response_model=ClinicalSummary,
        responses={404: {"model": ErrorResponse}},
    )
    def get_summary(run_id: RunIdParam) -> ClinicalSummary:
        return summaries.get_summary(run_id)

    @router.post(
        "/api/runs/{run_id}/summary",
        response_model=ClinicalSummary,
        responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
    )
    def create_summary(run_id: RunIdParam) -> ClinicalSummary:
        """Write the clinical course from this run's timeline, checking every sentence."""
        return summaries.create_summary(run_id)

    return router
