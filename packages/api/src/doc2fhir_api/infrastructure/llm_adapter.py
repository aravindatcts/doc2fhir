"""HTTPx-backed Ollama and OpenAI-compatible adapters for clinical-course summary generation."""

from __future__ import annotations

import urllib.parse
from typing import Any

import httpx

from doc2fhir_api.domain.summary_verifier import SummaryLLM


def _validate_http_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Unsupported LLM URL (expected http/https with host): {url!r}")
    return url


def _post_json(
    url: str,
    body: dict[str, Any],
    timeout_s: int,
    *,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    target = _validate_http_url(url)
    with httpx.Client(timeout=float(timeout_s), transport=transport) as client:
        resp = client.post(target, json=body)
        resp.raise_for_status()
        data = resp.json()
    if not isinstance(data, dict):
        raise RuntimeError("LLM server returned non-object JSON payload.")
    return data


def ollama_llm(
    model: str,
    url: str = "http://localhost:11434",
    *,
    timeout_s: int = 600,
    num_ctx: int = 16384,
    num_predict: int = 4096,
    transport: httpx.BaseTransport | None = None,
) -> SummaryLLM:
    """Local Ollama, JSON-constrained, temperature 0, thinking off."""
    base = _validate_http_url(url).rstrip("/")

    def call(prompt: str) -> str:
        body = {
            "model": model,
            "prompt": prompt,
            "format": "json",
            "stream": False,
            "think": False,
            "options": {"temperature": 0, "num_ctx": num_ctx, "num_predict": num_predict},
        }
        out = _post_json(f"{base}/api/generate", body, timeout_s, transport=transport)
        text = str(out.get("response") or "")
        if not text.strip():
            raise RuntimeError(
                f"the model returned an empty answer (done_reason={out.get('done_reason')}, "
                f"{out.get('eval_count')} tokens generated, {len(out.get('thinking') or '')} characters of "
                "thinking)"
            )
        return text

    return call


def openai_llm(
    model: str,
    base_url: str,
    *,
    timeout_s: int = 600,
    transport: httpx.BaseTransport | None = None,
) -> SummaryLLM:
    """An OpenAI-compatible chat endpoint (e.g. vLLM), JSON-constrained, temperature 0."""
    base = _validate_http_url(base_url).rstrip("/")

    def call(prompt: str) -> str:
        body = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0,
            "max_tokens": 2048,
            "response_format": {"type": "json_object"},
        }
        out = _post_json(f"{base}/chat/completions", body, timeout_s, transport=transport)
        choice = out["choices"][0]
        text = str(choice["message"].get("content") or "")
        if not text.strip():
            raise RuntimeError(
                f"the model returned an empty answer (finish_reason={choice.get('finish_reason')})"
            )
        return text

    return call


class OllamaSummaryLlmAdapter:
    """Implements `SummaryLlmPort` using local Ollama configuration."""

    def __init__(
        self,
        *,
        model: str,
        ollama_url: str,
        timeout_s: int,
        num_ctx: int,
        num_predict: int,
    ) -> None:
        self._model = model
        self._ollama_url = ollama_url
        self._timeout_s = timeout_s
        self._num_ctx = num_ctx
        self._num_predict = num_predict

    @property
    def model_name(self) -> str:
        return self._model

    def build(self) -> SummaryLLM:
        return ollama_llm(
            self._model,
            self._ollama_url,
            timeout_s=self._timeout_s,
            num_ctx=self._num_ctx,
            num_predict=self._num_predict,
        )


class StaticSummaryLlmAdapter:
    """Implements `SummaryLlmPort` wrapping an injected callable (for tests)."""

    def __init__(self, llm: SummaryLLM, *, model_name: str) -> None:
        self._llm = llm
        self._model_name = model_name

    @property
    def model_name(self) -> str:
        return self._model_name

    def build(self) -> SummaryLLM:
        return self._llm
