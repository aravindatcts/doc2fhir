"""Runs router: upload PDF, list runs (paginated), get detail, start extraction, serve PDF."""

from __future__ import annotations

from typing import Annotated

import anyio
from fastapi import APIRouter, File, Path, Query, Response, UploadFile, status
from fastapi.responses import FileResponse

from doc2fhir_api.application.runs_service import RunsService
from doc2fhir_api.presentation.schemas import (
    ErrorResponse,
    RunDetailResponse,
    RunListResponse,
    RunSummaryResponse,
    to_run_detail,
    to_run_summary,
)

RunIdParam = Annotated[str, Path(min_length=1, max_length=128)]


def build_runs_router(runs: RunsService, *, max_upload_bytes: int) -> APIRouter:
    router = APIRouter(tags=["runs"])

    @router.get("/api/runs", response_model=RunListResponse)
    def list_runs(
        response: Response,
        limit: Annotated[int | None, Query(ge=1, le=500)] = None,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> RunListResponse:
        page = runs.list_runs(limit=limit, offset=offset)
        response.headers["X-Total-Count"] = str(page.total)
        return RunListResponse(runs=[to_run_summary(rec) for rec in page.runs])

    @router.post(
        "/api/runs",
        response_model=RunSummaryResponse,
        status_code=status.HTTP_201_CREATED,
        responses={400: {"model": ErrorResponse}, 413: {"model": ErrorResponse}},
    )
    async def create_run(file: Annotated[UploadFile, File(...)]) -> RunSummaryResponse:
        content = await file.read(max_upload_bytes + 1)
        rec = await anyio.to_thread.run_sync(
            lambda: runs.create_run(raw_filename=file.filename, content=content)
        )
        return to_run_summary(rec)

    @router.post(
        "/api/runs/{run_id}/start",
        response_model=RunSummaryResponse,
        status_code=status.HTTP_202_ACCEPTED,
        responses={
            404: {"model": ErrorResponse},
            409: {"model": ErrorResponse},
            503: {"model": ErrorResponse},
        },
    )
    def start_run(run_id: RunIdParam) -> RunSummaryResponse:
        started = runs.start_run(run_id)
        return to_run_summary(started)

    @router.get(
        "/api/runs/{run_id}",
        response_model=RunDetailResponse,
        responses={404: {"model": ErrorResponse}},
    )
    def get_run(run_id: RunIdParam) -> RunDetailResponse:
        return to_run_detail(runs.get_run(run_id))

    @router.get(
        "/api/runs/{run_id}/pdf",
        responses={404: {"model": ErrorResponse}},
    )
    def get_run_pdf(run_id: RunIdParam) -> FileResponse:
        pdf_path, filename = runs.get_pdf(run_id)
        return FileResponse(path=pdf_path, media_type="application/pdf", filename=filename)

    return router
