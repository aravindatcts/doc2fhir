"""Environment-driven configuration for `doc2fhir-api`.

Reads defaults from `.env` (or a custom `--env-file`) with process environment variables
(`os.environ`) always taking precedence. Zero external dependencies.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from doc2fhir_fhir.client import DEFAULT_SERVER

DEFAULT_ENV_FILE = Path(".env")
DEFAULT_API_HOST = "127.0.0.1"
DEFAULT_API_PORT = 8000
DEFAULT_CORS_ORIGINS = ("http://localhost:5173", "http://127.0.0.1:5173")
DEFAULT_SESSIONS_DIR = Path("out") / "viewer_sessions"
DEFAULT_MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB
DEFAULT_MAX_CONCURRENT_RUNS = 2
DEFAULT_MAX_QUEUED_RUNS = 8
DEFAULT_FHIR_CACHE_TTL_S = 60.0
DEFAULT_FHIR_CACHE_MAX_ENTRIES = 128
DEFAULT_OLLAMA_URL = "http://localhost:11434"
DEFAULT_EXTRACT_MODEL = "medgemma2:e4b"
DEFAULT_SUMMARY_MODEL = "medgemma2:e4b"
DEFAULT_SUMMARY_TIMEOUT_S = 600
DEFAULT_SUMMARY_NUM_CTX = 16384
DEFAULT_SUMMARY_NUM_PREDICT = 4096

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


@dataclass(frozen=True)
class ApiConfig:
    host: str = DEFAULT_API_HOST
    port: int = DEFAULT_API_PORT
    cors_origins: tuple[str, ...] = DEFAULT_CORS_ORIGINS
    sessions_dir: Path = DEFAULT_SESSIONS_DIR
    max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES
    max_concurrent_runs: int = DEFAULT_MAX_CONCURRENT_RUNS
    max_queued_runs: int = DEFAULT_MAX_QUEUED_RUNS
    fhir_server: str | None = DEFAULT_SERVER
    fhir_cache_ttl_s: float = DEFAULT_FHIR_CACHE_TTL_S
    fhir_cache_max_entries: int = DEFAULT_FHIR_CACHE_MAX_ENTRIES
    ollama_url: str = DEFAULT_OLLAMA_URL
    extract_model: str = DEFAULT_EXTRACT_MODEL
    enable_ocr: bool = False
    summary_model: str = DEFAULT_SUMMARY_MODEL
    summary_timeout_s: int = DEFAULT_SUMMARY_TIMEOUT_S
    summary_num_ctx: int = DEFAULT_SUMMARY_NUM_CTX
    summary_num_predict: int = DEFAULT_SUMMARY_NUM_PREDICT
    api_token: str | None = None


def validate_bind_security(host: str, api_token: str | None) -> None:
    """Fail closed when binding beyond loopback without an explicit API token."""
    if host.strip().lower() not in LOOPBACK_HOSTS and not api_token:
        raise ValueError(
            f"Refusing to bind non-loopback host {host!r} without DOC2FHIR_API_TOKEN set. "
            "Set DOC2FHIR_API_TOKEN to enable Bearer authentication for remote access."
        )


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse a KEY=VALUE `.env` file, ignoring blank lines and `#` comments."""
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def _optional_str(raw: str | None, default: str | None) -> str | None:
    if raw is None:
        return default
    cleaned = raw.strip()
    if not cleaned or cleaned.lower() in ("none", "null", "false"):
        return None
    return cleaned


def _csv(raw: str | None, default: tuple[str, ...]) -> tuple[str, ...]:
    if raw is None:
        return default
    parts = tuple(p.strip() for p in raw.split(",") if p.strip())
    return parts or default


def _parse_bool(values: Mapping[str, str], key: str) -> bool:
    raw = values.get(key, "false").strip().lower()
    if raw in {"true", "1"}:
        return True
    if raw in {"false", "0"}:
        return False
    raise ValueError(f"Invalid boolean for {key}; use true or false")


def _parse_int(values: Mapping[str, str], key: str, default: int, *, minimum: int | None = None) -> int:
    raw = values.get(key)
    if raw is None:
        return default
    try:
        parsed = int(raw)
    except ValueError as exc:
        raise ValueError(f"Invalid integer for {key}: {raw!r}") from exc
    if minimum is not None and parsed < minimum:
        raise ValueError(f"{key} must be >= {minimum}, got {parsed}")
    return parsed


def _parse_float(
    values: Mapping[str, str], key: str, default: float, *, minimum: float | None = None
) -> float:
    raw = values.get(key)
    if raw is None:
        return default
    try:
        parsed = float(raw)
    except ValueError as exc:
        raise ValueError(f"Invalid float for {key}: {raw!r}") from exc
    if minimum is not None and parsed < minimum:
        raise ValueError(f"{key} must be >= {minimum}, got {parsed}")
    return parsed


def load_config(
    env_file: Path | None = DEFAULT_ENV_FILE,
    *,
    environ: Mapping[str, str] | None = None,
) -> ApiConfig:
    """Load `ApiConfig` from `env_file` (if present) overridden by `os.environ`."""
    merged: dict[str, str] = {}
    if env_file is not None:
        merged.update(parse_env_file(Path(env_file)))
    merged.update(os.environ if environ is None else environ)

    return ApiConfig(
        host=merged.get("DOC2FHIR_API_HOST", DEFAULT_API_HOST),
        port=_parse_int(merged, "DOC2FHIR_API_PORT", DEFAULT_API_PORT, minimum=1),
        cors_origins=_csv(merged.get("DOC2FHIR_CORS_ORIGINS"), DEFAULT_CORS_ORIGINS),
        sessions_dir=Path(merged.get("DOC2FHIR_SESSIONS_DIR", str(DEFAULT_SESSIONS_DIR))),
        max_upload_bytes=_parse_int(merged, "DOC2FHIR_MAX_UPLOAD_BYTES", DEFAULT_MAX_UPLOAD_BYTES, minimum=1),
        max_concurrent_runs=_parse_int(
            merged, "DOC2FHIR_MAX_CONCURRENT_RUNS", DEFAULT_MAX_CONCURRENT_RUNS, minimum=1
        ),
        max_queued_runs=_parse_int(merged, "DOC2FHIR_MAX_QUEUED_RUNS", DEFAULT_MAX_QUEUED_RUNS, minimum=0),
        fhir_server=_optional_str(merged.get("DOC2FHIR_FHIR_SERVER"), DEFAULT_SERVER),
        fhir_cache_ttl_s=_parse_float(
            merged, "DOC2FHIR_FHIR_CACHE_TTL_S", DEFAULT_FHIR_CACHE_TTL_S, minimum=0.0
        ),
        fhir_cache_max_entries=_parse_int(
            merged, "DOC2FHIR_FHIR_CACHE_MAX_ENTRIES", DEFAULT_FHIR_CACHE_MAX_ENTRIES, minimum=1
        ),
        ollama_url=merged.get("DOC2FHIR_OLLAMA_URL", DEFAULT_OLLAMA_URL),
        extract_model=merged.get("DOC2FHIR_EXTRACT_MODEL", DEFAULT_EXTRACT_MODEL),
        enable_ocr=_parse_bool(merged, "DOC2FHIR_ENABLE_OCR"),
        summary_model=merged.get("DOC2FHIR_SUMMARY_MODEL", DEFAULT_SUMMARY_MODEL),
        summary_timeout_s=_parse_int(
            merged, "DOC2FHIR_SUMMARY_TIMEOUT_S", DEFAULT_SUMMARY_TIMEOUT_S, minimum=1
        ),
        summary_num_ctx=_parse_int(merged, "DOC2FHIR_SUMMARY_NUM_CTX", DEFAULT_SUMMARY_NUM_CTX, minimum=256),
        summary_num_predict=_parse_int(
            merged, "DOC2FHIR_SUMMARY_NUM_PREDICT", DEFAULT_SUMMARY_NUM_PREDICT, minimum=1
        ),
        api_token=_optional_str(merged.get("DOC2FHIR_API_TOKEN"), None),
    )
