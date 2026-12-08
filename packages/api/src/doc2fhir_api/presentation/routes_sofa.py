"""Daily SOFA scoring router (per-run and cross-document patient SOFA reports)."""

from __future__ import annotations

from typing import Annotated

from doc2fhir_sofa import BaselineMode, SofaGuideline, SofaReport
from fastapi import APIRouter, Path, Query

from doc2fhir_api.application.sofa_service import ApiSofaSource, SofaService
from doc2fhir_api.presentation.schemas import ErrorResponse

IdParam = Annotated[str, Path(min_length=1, max_length=128)]


def build_sofa_router(sofa_service: SofaService) -> APIRouter:
    router = APIRouter(tags=["sofa"])

    @router.get(
        "/api/runs/{run_id}/sofa",
        response_model=SofaReport,
        responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
    )
    def get_run_sofa(
        run_id: IdParam,
        guideline: Annotated[SofaGuideline, Query()] = "sofa-1996-sepsis3",
        source: Annotated[ApiSofaSource, Query()] = "combined",
        baseline: Annotated[BaselineMode, Query()] = "first_day",
        allow_spo2_fallback: bool = False,
        assume_room_air_fio2: bool = False,
        refresh: bool = False,
    ) -> SofaReport:
        """Deterministic daily SOFA trajectory for one run (combined with FHIR server or server-only)."""
        return sofa_service.get_run_sofa(
            run_id,
            guideline=guideline,
            source=source,
            baseline=baseline,
            allow_spo2_fallback=allow_spo2_fallback,
            assume_room_air_fio2=assume_room_air_fio2,
            refresh=refresh,
        )

    @router.get(
        "/api/patients/{patient_id}/sofa",
        response_model=SofaReport,
        responses={404: {"model": ErrorResponse}},
    )
    def get_patient_sofa(
        patient_id: IdParam,
        guideline: Annotated[SofaGuideline, Query()] = "sofa-1996-sepsis3",
        source: Annotated[ApiSofaSource, Query()] = "combined",
        baseline: Annotated[BaselineMode, Query()] = "first_day",
        allow_spo2_fallback: bool = False,
        assume_room_air_fio2: bool = False,
        refresh: bool = False,
    ) -> SofaReport:
        """Deterministic daily SOFA trajectory across all completed runs and/or FHIR server for a patient."""
        return sofa_service.get_patient_sofa(
            patient_id,
            guideline=guideline,
            source=source,
            baseline=baseline,
            allow_spo2_fallback=allow_spo2_fallback,
            assume_room_air_fio2=assume_room_air_fio2,
            refresh=refresh,
        )

    return router
