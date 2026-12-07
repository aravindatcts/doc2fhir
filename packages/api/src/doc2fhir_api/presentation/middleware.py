"""HTTP middleware: security headers, optional Bearer auth, structured logging, and error mapping."""

from __future__ import annotations

import hmac
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response, status
from fastapi.responses import JSONResponse

from doc2fhir_api.application.errors import (
    ConflictError,
    NotFoundError,
    PayloadTooLargeError,
    RunUnavailableError,
    ValidationFailedError,
)

logger = logging.getLogger("doc2fhir_api.http")
_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")

SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Content-Security-Policy": "default-src 'self'",
}


def register_middleware_and_handlers(app: FastAPI, *, api_token: str | None = None) -> None:
    """Attach security headers, optional Bearer auth, structured request logging, and error handlers."""

    @app.middleware("http")
    async def security_and_observability(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        incoming_id = request.headers.get("X-Request-ID", "")
        request_id = incoming_id if _REQUEST_ID.fullmatch(incoming_id) else uuid.uuid4().hex[:12]
        t0 = time.perf_counter()

        is_private_api = request.url.path.startswith("/api/") and request.url.path != "/api/health"
        if api_token and is_private_api:
            auth = request.headers.get("Authorization", "")
            prefix = "Bearer "
            supplied = auth[len(prefix) :] if auth.startswith(prefix) else ""
            if not supplied or not hmac.compare_digest(supplied.encode(), api_token.encode()):
                resp: Response = JSONResponse(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    content={"detail": "Unauthorized."},
                    headers={"WWW-Authenticate": "Bearer"},
                )
            else:
                resp = await call_next(request)
        else:
            resp = await call_next(request)

        for header, value in SECURITY_HEADERS.items():
            resp.headers.setdefault(header, value)
        if is_private_api:
            resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Request-ID"] = request_id
        duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        logger.info(
            "http_request request_id=%s method=%s route=%s status=%d duration_ms=%.2f",
            request_id,
            request.method,
            getattr(request.scope.get("route"), "path", "unmatched"),
            resp.status_code,
            duration_ms,
        )
        return resp

    @app.exception_handler(NotFoundError)
    async def _not_found(_req: Request, exc: NotFoundError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={"detail": str(exc)})

    @app.exception_handler(ConflictError)
    async def _conflict(_req: Request, exc: ConflictError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_409_CONFLICT, content={"detail": str(exc)})

    @app.exception_handler(ValidationFailedError)
    async def _bad_request(_req: Request, exc: ValidationFailedError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content={"detail": str(exc)})

    @app.exception_handler(PayloadTooLargeError)
    async def _too_large(_req: Request, exc: PayloadTooLargeError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_413_CONTENT_TOO_LARGE, content={"detail": str(exc)})

    @app.exception_handler(RunUnavailableError)
    async def _run_unavailable(_req: Request, exc: RunUnavailableError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content={"detail": str(exc)})
