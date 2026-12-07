"""Health-check router."""

from __future__ import annotations

from fastapi import APIRouter

from doc2fhir_api.presentation.schemas import HealthResponse


def build_health_router() -> APIRouter:
    router = APIRouter(tags=["health"])

    @router.get("/api/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return HealthResponse(status="ok")

    return router
