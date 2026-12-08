"""Composition root for `doc2fhir-api`: wires infrastructure adapters, application services, and routes."""

from __future__ import annotations

from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from doc2fhir_extract.progress import stderr_progress
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from doc2fhir_api.application.ports import ExtractionPort, SummaryLlmPort
from doc2fhir_api.application.review_service import ReviewService
from doc2fhir_api.application.runs_service import RunsService
from doc2fhir_api.application.sofa_service import SofaService
from doc2fhir_api.application.summary_service import SummaryService
from doc2fhir_api.application.timeline_service import TimelineService
from doc2fhir_api.config import ApiConfig, load_config
from doc2fhir_api.domain.summary_verifier import SummaryLLM
from doc2fhir_api.infrastructure.artifact_store import LocalArtifactStore
from doc2fhir_api.infrastructure.fhir_adapter import FhirTimelineAdapter, ServerCache
from doc2fhir_api.infrastructure.llm_adapter import OllamaSummaryLlmAdapter, StaticSummaryLlmAdapter
from doc2fhir_api.infrastructure.pipeline_adapter import (
    CallableExtractionAdapter,
    PdfRunner,
    PipelineExtractionAdapter,
)
from doc2fhir_api.infrastructure.sqlite_store import RunStore
from doc2fhir_api.presentation.middleware import register_middleware_and_handlers
from doc2fhir_api.presentation.routes_health import build_health_router
from doc2fhir_api.presentation.routes_review import build_review_router
from doc2fhir_api.presentation.routes_runs import build_runs_router
from doc2fhir_api.presentation.routes_sofa import build_sofa_router
from doc2fhir_api.presentation.routes_summary import build_summary_router
from doc2fhir_api.presentation.routes_timeline import build_timeline_router


def create_app(
    *,
    config: ApiConfig | None = None,
    sessions_dir: Path | None = None,
    runner: PdfRunner | None = None,
    max_upload_bytes: int | None = None,
    max_concurrent_runs: int | None = None,
    max_queued_runs: int | None = None,
    fhir_base_url: str | None = None,
    fhir_transport: httpx.BaseTransport | None = None,
    fhir_cache_ttl_s: float | None = None,
    summary_llm: SummaryLLM | None = None,
    summary_model: str | None = None,
    ollama_url: str | None = None,
    api_token: str | None = None,
) -> FastAPI:
    """Assemble and return the configured FastAPI application."""
    cfg = config or load_config()
    eff_sessions_dir = sessions_dir if sessions_dir is not None else cfg.sessions_dir
    eff_max_upload_bytes = max_upload_bytes if max_upload_bytes is not None else cfg.max_upload_bytes
    eff_max_workers = max_concurrent_runs if max_concurrent_runs is not None else cfg.max_concurrent_runs
    eff_max_queue = max_queued_runs if max_queued_runs is not None else cfg.max_queued_runs
    eff_fhir_cache_ttl_s = fhir_cache_ttl_s if fhir_cache_ttl_s is not None else cfg.fhir_cache_ttl_s
    eff_summary_model = summary_model if summary_model is not None else cfg.summary_model
    eff_ollama_url = ollama_url if ollama_url is not None else cfg.ollama_url
    eff_api_token = api_token if api_token is not None else cfg.api_token

    artifacts = LocalArtifactStore(Path(eff_sessions_dir))
    repo = RunStore(artifacts.base_dir / "runs.db")
    repo.recover_orphaned_runs()

    executor = ThreadPoolExecutor(max_workers=eff_max_workers, thread_name_prefix="doc2fhir-run")

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            executor.shutdown(wait=False, cancel_futures=False)

    app = FastAPI(title="doc2fhir Viewer API", version="0.1.0", lifespan=lifespan)
    register_middleware_and_handlers(app, api_token=eff_api_token)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(cfg.cors_origins),
        allow_methods=["GET", "POST", "PUT"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
    )

    extractor: ExtractionPort = (
        CallableExtractionAdapter(runner)
        if runner is not None
        else PipelineExtractionAdapter(
            extract_model=cfg.extract_model, ollama_url=eff_ollama_url, enable_ocr=cfg.enable_ocr
        )
    )
    server_cache = ServerCache(ttl_s=eff_fhir_cache_ttl_s, max_entries=cfg.fhir_cache_max_entries)
    fhir_adapter = FhirTimelineAdapter(
        base_url=fhir_base_url,
        cache=server_cache,
        transport=fhir_transport,
    )
    llm_port: SummaryLlmPort = (
        StaticSummaryLlmAdapter(summary_llm, model_name=eff_summary_model)
        if summary_llm is not None
        else OllamaSummaryLlmAdapter(
            model=eff_summary_model,
            ollama_url=eff_ollama_url,
            timeout_s=cfg.summary_timeout_s,
            num_ctx=cfg.summary_num_ctx,
            num_predict=cfg.summary_num_predict,
        )
    )

    runs_service = RunsService(
        repo=repo,
        artifacts=artifacts,
        extractor=extractor,
        executor=executor,
        max_upload_bytes=eff_max_upload_bytes,
        max_workers=eff_max_workers,
        max_queued=eff_max_queue,
        progress_sink=stderr_progress(),
    )
    timeline_service = TimelineService(repo=repo, artifacts=artifacts, fhir_source=fhir_adapter)
    sofa_service = SofaService(repo=repo, artifacts=artifacts, fhir_source=fhir_adapter)
    summary_service = SummaryService(
        repo=repo,
        artifacts=artifacts,
        timelines=timeline_service,
        llm_port=llm_port,
    )

    app.include_router(build_health_router())
    app.include_router(build_runs_router(runs_service, max_upload_bytes=eff_max_upload_bytes))
    app.include_router(build_review_router(ReviewService(repo, artifacts, repo)))
    app.include_router(build_timeline_router(timeline_service))
    app.include_router(build_sofa_router(sofa_service))
    app.include_router(build_summary_router(summary_service))
    return app


def create_default_app() -> FastAPI:
    """Factory for `uvicorn doc2fhir_api.app:create_default_app --factory` (no import-time side effects)."""
    cfg = load_config()
    return create_app(config=cfg, fhir_base_url=cfg.fhir_server)
