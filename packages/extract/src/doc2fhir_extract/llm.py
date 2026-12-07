"""LLM channel adapter: MedGemma (local Ollama or OpenAI-compatible) through LangExtract.

Pure grounding and clinical verification rules live in `doc2fhir_extract.llm_grounding` and are
re-exported here for backward compatibility.
"""

from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from doc2fhir_extract.llm_grounding import (
    CLASS_TO_KIND as CLASS_TO_KIND,
)
from doc2fhir_extract.llm_grounding import (
    CONTEXT_VALUES as CONTEXT_VALUES,
)
from doc2fhir_extract.llm_grounding import (
    MAX_COMPONENT_TOKENS as MAX_COMPONENT_TOKENS,
)
from doc2fhir_extract.llm_grounding import (
    MED_STATUS_WORDS as MED_STATUS_WORDS,
)
from doc2fhir_extract.llm_grounding import (
    PROC_STATUS_WORDS as PROC_STATUS_WORDS,
)
from doc2fhir_extract.llm_grounding import (
    STATUS_VALUES as STATUS_VALUES,
)
from doc2fhir_extract.llm_grounding import (
    PageExtractor as PageExtractor,
)
from doc2fhir_extract.llm_grounding import (
    RawExtraction as RawExtraction,
)
from doc2fhir_extract.llm_grounding import (
    allowed_values as allowed_values,
)
from doc2fhir_extract.llm_grounding import (
    ground_raw_extractions as ground_raw_extractions,
)
from doc2fhir_extract.progress import Progress, format_duration
from doc2fhir_extract.prompts import EXAMPLE_EXTRACTIONS, EXAMPLE_TEXT, PROMPT

# --------------------------------------------------------------------------- configuration


@dataclass(frozen=True)
class LLMConfig:
    model: str = "medgemma2:e4b"
    ollama_url: str = "http://localhost:11434"
    chunk_chars: int = 1500
    timeout_s: int = 600
    num_ctx: int = 8192
    # Output cap per model call (Ollama num_predict). Prompt + examples + a chunk use ~2,000 of the num_ctx
    # tokens; uncapped, a dense table page ran past the context for 10+ minutes. At ~23 tokens/s this bounds a
    # call to ~4.5 min. A reply cut off at the cap is not valid JSON: that chunk is lost and reported
    # (`llm_output_not_parsed`).
    max_output_tokens: int = 6000
    keep_alive_s: int = 300
    unload_after: bool = True  # free GPU memory when the document is done (shared 16 GB machines)
    llm_only_policy: str = "review"  # "review" | "accept_if_exact"
    skip_pages_covered: float | None = None  # skip pages where rules cover >= this share of lines
    # "ollama" (default) or "openai": an OpenAI-compatible server such as vLLM at `base_url` (e.g.
    # http://localhost:8000/v1). Same prompt, examples, JSON-constrained output and parsing either way.
    provider: str = "ollama"
    base_url: str | None = None


def _validate_http_url(url: str) -> str:
    """Ensure only http/https schemes reach urllib.request.urlopen (blocks file:// and custom schemes)."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Unsupported LLM URL (expected http/https with host): {url!r}")
    return url


def _to_raw(ex: Any) -> RawExtraction:
    ci = ex.char_interval
    attrs = {str(k): str(v) for k, v in (ex.attributes or {}).items() if v is not None}
    return RawExtraction(
        cls=str(ex.extraction_class).strip().lower(),
        text=str(ex.extraction_text),
        attributes=attrs,
        lx_status=ex.alignment_status.value if ex.alignment_status else "none",
        lx_start=ci.start_pos if ci is not None else None,
        lx_end=ci.end_pos if ci is not None else None,
    )


def raw_from_model_output(page_text: str, model_output: str) -> list[RawExtraction]:
    """Parse a recorded model output and align it with LangExtract's resolver (replay without a model)."""
    from langextract.providers.ollama import OLLAMA_FORMAT_HANDLER
    from langextract.resolver import Resolver

    resolver = Resolver(format_handler=OLLAMA_FORMAT_HANDLER)
    extractions = resolver.resolve(model_output)
    return [_to_raw(ex) for ex in resolver.align(extractions, page_text, 0, 0)]


@dataclass
class CallStat:
    seconds: float
    output_chars: int
    parsed: bool
    classes: dict[str, int] = field(default_factory=dict)  # extractions in the reply, by class
    output: str = ""  # the raw reply, kept so a lost call can be audited
    prompt_tokens: int | None = None  # as reported by the server
    output_tokens: int | None = None
    stop_reason: str | None = None  # "length" = cut off at the output cap

    @property
    def extractions(self) -> int:
        return sum(self.classes.values())


def count_classes(parsed: Any) -> dict[str, int]:
    """Extractions by class in a parsed LangExtract reply: [{"lab": "...", "lab_attributes": {...}}, ...]."""
    counts: dict[str, int] = {}
    for item in parsed if isinstance(parsed, list) else []:
        if isinstance(item, dict):
            for key in item:
                if not str(key).endswith("_attributes"):
                    counts[str(key)] = counts.get(str(key), 0) + 1
    return counts


@dataclass
class LangExtractRunner:
    """Default PageExtractor: LangExtract + local Ollama. Records per-call latency and format compliance."""

    config: LLMConfig = field(default_factory=LLMConfig)
    calls: list[CallStat] = field(default_factory=list)
    progress: Progress | None = None  # one line per model call (a page can need several)
    _model: Any = None

    def _build(self) -> Any:
        from langextract.providers.ollama import OLLAMA_FORMAT_HANDLER, OllamaLanguageModel

        calls = self.calls
        report = self.progress
        c = self.config
        if c.provider not in ("ollama", "openai"):
            raise ValueError(f"unknown LLM provider {c.provider!r} (use 'ollama' or 'openai')")
        base_url = _validate_http_url((c.base_url or "").rstrip("/")) if c.provider == "openai" else ""

        class _Recording(OllamaLanguageModel):
            _usage: dict[str, Any] | None = None

            def _post_ollama_json(
                self, api_url: str, payload: Any, request_timeout: int, num_threads: Any, model: str
            ) -> Any:
                response: Mapping[str, Any]
                if c.provider == "openai":
                    response = _openai_chat(base_url, payload, request_timeout)
                else:
                    response = super()._post_ollama_json(
                        api_url, payload, request_timeout, num_threads, model
                    )
                self._usage = dict(response)
                return response

            def infer(self, batch_prompts: Sequence[str], **kwargs: Any) -> Iterator[Sequence[Any]]:
                for prompt in batch_prompts:
                    t0 = time.perf_counter()
                    self._usage = None
                    outs = next(iter(super().infer([prompt], **kwargs)))
                    raw = outs[0].output if outs else ""
                    try:
                        classes = count_classes(OLLAMA_FORMAT_HANDLER.parse_output(raw or ""))
                        ok = True
                    except Exception:  # noqa: BLE001 - any parse failure counts as non-compliant
                        classes, ok = {}, False
                    usage: dict[str, Any] = self._usage or {}
                    stat = CallStat(
                        round(time.perf_counter() - t0, 2),
                        len(raw or ""),
                        ok,
                        classes,
                        output=raw or "",
                        prompt_tokens=usage.get("prompt_eval_count"),
                        output_tokens=usage.get("eval_count"),
                        stop_reason=usage.get("done_reason"),
                    )
                    calls.append(stat)
                    if report is not None:
                        report(call_line(len(calls), stat))
                    yield outs

        return _Recording(
            model_id=c.model,
            model_url=_validate_http_url(c.ollama_url),
            timeout=c.timeout_s,
            temperature=0.0,
            num_ctx=c.num_ctx,
            max_output_tokens=c.max_output_tokens,
            keep_alive=c.keep_alive_s,
        )

    def __call__(self, page_text: str) -> list[RawExtraction]:
        import langextract as lx
        from langextract.core import data as lx_data

        if self._model is None:
            self._model = self._build()
        examples = [
            lx_data.ExampleData(
                text=EXAMPLE_TEXT,
                extractions=[
                    lx_data.Extraction(extraction_class=c, extraction_text=t, attributes=dict(a) or None)
                    for c, t, a in EXAMPLE_EXTRACTIONS
                ],
            )
        ]
        result = lx.extract(
            text_or_documents=page_text,
            prompt_description=PROMPT,
            examples=examples,
            model=self._model,
            fence_output=False,
            use_schema_constraints=False,
            max_char_buffer=self.config.chunk_chars,
            batch_length=1,
            max_workers=1,
            show_progress=False,
            resolver_params={"suppress_parse_errors": True},
        )
        return [_to_raw(ex) for ex in (result.extractions or [])]

    def unload(self) -> None:
        if self.config.provider != "ollama":
            return  # an OpenAI-compatible server manages its own memory
        target = _validate_http_url(f"{self.config.ollama_url.rstrip('/')}/api/generate")
        req = urllib.request.Request(  # noqa: S310 - scheme validated above
            target,
            data=json.dumps({"model": self.config.model, "keep_alive": 0}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=30):  # noqa: S310 - scheme validated above
            pass


def _openai_chat(base_url: str, payload: Any, timeout: int) -> dict[str, Any]:
    """Send LangExtract's Ollama /api/generate request to an OpenAI-compatible chat endpoint instead."""
    options = payload.get("options") or {}
    body: dict[str, Any] = {
        "model": payload["model"],
        "messages": [{"role": "user", "content": payload["prompt"]}],
        "temperature": options.get("temperature", 0.0),
        "stream": False,
    }
    if options.get("num_predict"):
        body["max_tokens"] = options["num_predict"]
    if payload.get("format") == "json":
        body["response_format"] = {"type": "json_object"}
    target = _validate_http_url(f"{base_url.rstrip('/')}/chat/completions")
    req = urllib.request.Request(  # noqa: S310 - scheme validated above
        target,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - scheme validated above
        out = json.loads(resp.read())
    choice = out["choices"][0]
    usage = out.get("usage") or {}
    return {
        "response": choice["message"].get("content") or "",
        "done_reason": choice.get("finish_reason"),
        "prompt_eval_count": usage.get("prompt_tokens"),
        "eval_count": usage.get("completion_tokens"),
    }


def call_line(n: int, stat: CallStat) -> str:
    """Progress line for one model call."""
    if not stat.parsed:
        return (
            f"  LLM call {n}: {format_duration(stat.seconds)}, {stat.output_chars} characters out; "
            "NOT valid extraction JSON, this part of the page is lost"
        )
    by_class = ", ".join(f"{k} {v}" for k, v in sorted(stat.classes.items(), key=lambda kv: -kv[1]))
    return (
        f"  LLM call {n}: {format_duration(stat.seconds)}, {stat.extractions} extractions"
        + (f" ({by_class})" if by_class else "")
        + f", {stat.output_chars} characters out"
    )
