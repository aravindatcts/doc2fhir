"""Public facade for the `doc2fhir-api` FastAPI application."""

from __future__ import annotations

from doc2fhir_api.application.runs_service import (
    PROCESSING_MESSAGE as PROCESSING_MESSAGE,
)
from doc2fhir_api.application.runs_service import (
    UPLOADED_MESSAGE as UPLOADED_MESSAGE,
)
from doc2fhir_api.bootstrap import (
    create_app as create_app,
)
from doc2fhir_api.bootstrap import (
    create_default_app as create_default_app,
)
from doc2fhir_api.config import (
    DEFAULT_MAX_UPLOAD_BYTES as DEFAULT_MAX_UPLOAD_BYTES,
)
from doc2fhir_api.config import (
    DEFAULT_SESSIONS_DIR as DEFAULT_SESSIONS_DIR,
)
from doc2fhir_api.config import (
    DEFAULT_SUMMARY_MODEL as DEFAULT_SUMMARY_MODEL,
)
from doc2fhir_api.infrastructure.pipeline_adapter import PdfRunner as PdfRunner
