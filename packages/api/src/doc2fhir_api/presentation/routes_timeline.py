"""Patient timeline router (single-run and cross-document patient timelines)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path

from doc2fhir_api.application.timeline_service import TimelineService
from doc2fhir_api.domain.timeline_models import TimelineResponse
from doc2fhir_api.presentation.schemas import ErrorResponse

IdParam = Annotated[str, Path(min_length=1, max_length=128)]


def build_timeline_router(timelines: TimelineService) -> APIRouter:
    router = APIRouter(tags=["timeline"])

    @router.get(
        "/api/runs/{run_id}/timeline",
        response_model=TimelineResponse,
        responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
    )
    def get_timeline(run_id: IdParam, refresh: bool = False) -> TimelineResponse:
        """Patient timeline for one run: its FHIR bundle combined with the FHIR server's resources."""
        return timelines.get_run_timeline(run_id, refresh=refresh)

    @router.get(
        "/api/patients/{patient_id}/timeline",
        response_model=TimelineResponse,
        responses={404: {"model": ErrorResponse}},
    )
    def get_patient_timeline(patient_id: IdParam, refresh: bool = False) -> TimelineResponse:
        """One timeline from every completed run of this patient, combined with FHIR server resources."""
        return timelines.get_patient_timeline(patient_id, refresh=refresh)

    return router
