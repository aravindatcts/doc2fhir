"""LLM channel: MedGemma (local Ollama) through LangExtract, with strict grounding.

Acceptance rules (from spike S0, docs/spikes/S0-langextract-medgemma.md):
- An extraction is grounded only if LangExtract matched it EXACTLY, or our own independent search finds the
  quote (exact or after case/whitespace normalization). LangExtract's fuzzy/lesser alignments are not trusted:
  in S0 they attached made-up items to nearby real text.
- Our fuzzy match, or a reworded quote whose words all appear in one sentence, is kept as NEEDS_REVIEW.
- Anything else is rejected as not on the page and reported as an issue (it never becomes a finding).
- Values must appear as whole tokens inside the matched text. Units the model adds that are not on the
  page are never used.
- Diagnosis context (negation, certainty, family) from the model is checked against deterministic context
  detection on the same text; disagreements go to review.

The model call is injectable (`PageExtractor`), so all of the above is tested without a model.
"""

from __future__ import annotations

import json
import re
import time
import urllib.request
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from doc2fhir_contracts import (
    Certainty,
    Channel,
    Citation,
    Coding,
    Experiencer,
    Finding,
    FindingKind,
    FindingStatus,
    GroundingStatus,
    Issue,
    Polarity,
    Severity,
    Stage,
)

from doc2fhir_extract import catalog
from doc2fhir_extract.context import (
    detect_context,
    effective_time_at,
    line_at,
    measurement_context,
    negated_qualifier,
    sentence_spans,
    specimen_quality_problem,
)
from doc2fhir_extract.grounding import ground_quote, make_citation
from doc2fhir_extract.ids import finding_id
from doc2fhir_extract.pdf import PageText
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


CLASS_TO_KIND = {
    "lab": FindingKind.LAB,
    "vital": FindingKind.VITAL,
    "diagnosis": FindingKind.DIAGNOSIS,
    "medication": FindingKind.MEDICATION,
    "procedure": FindingKind.PROCEDURE,
}
# Attribute values the prompt allows (prompts/clinical_extraction.txt). Any other value sends the finding to
# review (`invalid_attribute`). Context values apply to every class; `status` values depend on the class.
CONTEXT_VALUES: dict[str, set[str]] = {
    "polarity": {"affirmed", "negated"},
    "experiencer": {"patient", "family"},
    "certainty": {"certain", "suspected"},
}
STATUS_VALUES: dict[FindingKind, set[str]] = {
    FindingKind.MEDICATION: {"given", "ordered", "continued", "held", "discontinued", "planned", "not_given"},
    FindingKind.PROCEDURE: {"performed", "planned", "ordered", "canceled", "declined", "historical"},
}


def allowed_values(kind: FindingKind) -> dict[str, set[str]]:
    """Allowed attribute values for a class of finding."""
    if kind in STATUS_VALUES:
        return {**CONTEXT_VALUES, "status": STATUS_VALUES[kind]}
    return dict(CONTEXT_VALUES)


# --------------------------------------------------------------------------- raw model output


@dataclass(frozen=True)
class RawExtraction:
    """One extraction as returned by LangExtract (before our grounding)."""

    cls: str
    text: str
    attributes: dict[str, str]
    lx_status: str  # match_exact | match_fuzzy | match_lesser | match_greater | none
    lx_start: int | None = None
    lx_end: int | None = None


PageExtractor = Callable[[str], list[RawExtraction]]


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
        base_url = (c.base_url or "").rstrip("/")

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
            model_url=c.ollama_url,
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
        req = urllib.request.Request(
            f"{self.config.ollama_url.rstrip('/')}/api/generate",
            data=json.dumps({"model": self.config.model, "keep_alive": 0}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=30):
            pass


def _openai_chat(base_url: str, payload: Any, timeout: int) -> dict[str, Any]:
    """Send LangExtract's Ollama /api/generate request to an OpenAI-compatible chat endpoint instead.

    The prompt text is the same; the server applies the model's chat template, as Ollama does. Output is
    constrained to JSON (Ollama `format: json` <-> `response_format: json_object`). The reply is returned
    in Ollama's shape so LangExtract parses it the same way.
    """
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
    req = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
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


# --------------------------------------------------------------------------- grounding of raw output

_TOKEN = re.compile(r"[A-Za-z0-9%][A-Za-z0-9.'/%*^-]*")
MAX_COMPONENT_TOKENS = 15


def _tokens(text: str) -> list[tuple[str, int, int]]:
    out = []
    for m in _TOKEN.finditer(text):
        tok = m.group(0).rstrip(".,;:").lower()
        if tok:
            out.append((tok, m.start(), m.start() + len(tok)))
    return out


def _component_span(page: PageText, quote: str, hint: int | None) -> tuple[int, int] | None:
    """If every word of a reworded quote appears in one sentence of the page, return the covering span."""
    qtoks = [t for t, _, _ in _tokens(quote)]
    if not qtoks or len(qtoks) > MAX_COMPONENT_TOKENS:
        return None
    candidates: list[tuple[int, int]] = []
    for start, end in sentence_spans(page):
        sent_toks = _tokens(page.text[start:end])
        positions = []
        for qt in qtoks:
            hit = next((ps for t, ps, _ in sent_toks if t == qt), None)
            if hit is None:
                break
            positions.append((start + hit, start + hit + len(qt)))
        else:
            candidates.append((min(p[0] for p in positions), max(p[1] for p in positions)))
    if not candidates:
        return None
    if hint is not None:
        return min(candidates, key=lambda c: abs(c[0] - hint))
    return candidates[0]


@dataclass(frozen=True)
class _Grounded:
    start: int
    end: int
    status: GroundingStatus
    score: float
    reworded: bool = False


def _ground(page: PageText, raw: RawExtraction) -> _Grounded | None:
    if (
        raw.lx_status == "match_exact"
        and raw.lx_start is not None
        and raw.lx_end is not None
        and page.text[raw.lx_start : raw.lx_end] == raw.text
    ):
        return _Grounded(raw.lx_start, raw.lx_end, GroundingStatus.EXACT, 1.0)
    g = ground_quote(page, raw.text, hint_start=raw.lx_start)
    if g.found and g.start is not None and g.end is not None:
        return _Grounded(g.start, g.end, g.status, g.score)
    comp = _component_span(page, raw.text, raw.lx_start)
    if comp:
        return _Grounded(comp[0], comp[1], GroundingStatus.FUZZY, 0.5, reworded=True)
    return None


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def _issue(code: str, message: str, page: int, severity: Severity = Severity.WARNING) -> Issue:
    return Issue(severity=severity, stage=Stage.GROUNDING, code=code, message=message, page=page)


def ground_raw_extractions(
    *, document_id: str, page: PageText, raws: list[RawExtraction]
) -> tuple[list[Finding], list[Issue]]:
    """Turn raw LLM extractions into findings (accepted / needs_review) or rejection issues."""
    findings: list[Finding] = []
    issues: list[Issue] = []
    seen_ids: set[str] = set()

    for raw in raws:
        kind = CLASS_TO_KIND.get(raw.cls)
        if kind is None:
            issues.append(
                _issue("llm_unknown_class", f"Unknown class {raw.cls!r} for {raw.text!r}.", page.page_number)
            )
            continue
        g = _ground(page, raw)
        if g is None:
            issues.append(
                _issue(
                    "llm_ungrounded_rejected",
                    f"LLM {raw.cls} {raw.text!r} is not in the page text "
                    f"(LangExtract: {raw.lx_status}); rejected.",
                    page.page_number,
                )
            )
            continue

        reasons: list[str] = []
        if g.reworded:
            reasons.append("reworded_quote_words_in_one_sentence")
        elif g.status is GroundingStatus.FUZZY:
            reasons.append("fuzzy_grounding")

        attrs = dict(raw.attributes)
        for key, allowed in allowed_values(kind).items():
            if key in attrs and attrs[key].lower() not in allowed:
                reasons.append(f"invalid_attribute:{key}={attrs[key]}")

        cit = make_citation(
            document_id=document_id,
            page=page,
            start=g.start,
            end=g.end,
            channel=Channel.LLM,
            status=g.status,
            score=g.score,
        )
        span_text = page.text[cit.char_start : cit.char_end]
        effective = effective_time_at(page, cit.char_start)

        if kind in (FindingKind.LAB, FindingKind.VITAL):
            made, rejected = _measurement_findings(
                document_id, page, raw, attrs, cit, span_text, effective, reasons
            )
            if rejected:
                issues.append(_issue("llm_value_not_in_source", rejected, page.page_number))
            new = made
        elif kind is FindingKind.DIAGNOSIS:
            new = [_diagnosis_finding(document_id, page, raw, attrs, cit, effective, reasons)]
        elif kind is FindingKind.MEDICATION:
            new = [_medication_finding(document_id, page, raw, attrs, cit, effective, reasons)]
        elif kind is FindingKind.PROCEDURE:
            new = [_procedure_finding(document_id, page, raw, attrs, cit, effective, reasons)]
        else:
            new = [_other_finding(document_id, page, raw, kind, attrs, cit, effective, reasons)]

        for f in new:
            if f.finding_id in seen_ids:
                continue  # same span extracted twice (e.g. two passes / overlapping chunks)
            seen_ids.add(f.finding_id)
            findings.append(f)

    return findings, issues


def _status(reasons: list[str]) -> tuple[FindingStatus, str | None]:
    if reasons:
        return FindingStatus.NEEDS_REVIEW, ";".join(reasons)
    return FindingStatus.ACCEPTED, None


def _unit_in_span(unit_attr: str, span_text: str) -> bool:
    """True if `unit_attr` appears in `span_text` as a standalone unit token, not inside a word."""
    norm_u = _norm(unit_attr)
    if not norm_u:
        return False
    prefix = r"(?<![A-Za-z])" if norm_u[0].isalpha() else ""
    suffix = r"(?![A-Za-z])" if norm_u[-1].isalpha() else ""
    return re.search(prefix + re.escape(norm_u) + suffix, _norm(span_text)) is not None


def _bp_pattern(sys_val: str, dia_val: str) -> str:
    """`sys_val/dia_val` as whole numbers (not inside '184/500')."""
    return rf"(?<![\d.]){re.escape(sys_val)}\s*/\s*{re.escape(dia_val)}(?![\d])(?!\.\d)"


def _number_pattern(value: str) -> str:
    """`value` as a whole number token: not part of a longer number or a decimal ('4' is not in '4.2')."""
    return rf"(?<![\d.]){re.escape(value)}(?!\d)(?!\.\d)"


def _value_starts(cit: Citation, span_text: str, pattern: str) -> list[int]:
    return [cit.char_start + m.start() for m in re.finditer(pattern, span_text)]


@dataclass(frozen=True)
class _LabelBinding:
    """The catalog label a value belongs to on the page, and why it is not a clean binding (if so)."""

    label: str | None  # as written on the page
    hit: catalog.LabelHit | None
    reasons: tuple[str, ...] = ()


def _model_concept_key(name: str | None) -> str | None:
    """The catalog concept the model named (only compared with the page, never used as the concept)."""
    if not name:
        return None
    if catalog.is_blood_pressure(name):
        return "blood_pressure"
    concept = catalog.lookup_measurement(name)
    return concept.key if concept is not None else None


def _bind_label(
    page: PageText, cit: Citation, value_starts: list[int], model_key: str | None
) -> _LabelBinding:
    """What was measured comes from the page, not from the model's `name`.

    For each place the value occurs in the quote, its label is the nearest catalog label before it on the
    same line. A clean binding has the label inside the quote and no other number between label and value
    (so the '2.2' of 'Lactate 4.2 mmol/L Ref 0.5-2.2' is not bound to lactate). Clean bindings are
    preferred, and among them one whose concept matches the model's name."""
    options: list[_LabelBinding] = []
    for pos in value_starts:
        ln = line_at(page, pos)
        line_start = ln.start if ln is not None else cit.char_start
        before = page.text[line_start:pos]
        hit = catalog.nearest_measurement_label(before)
        if hit is None:
            options.append(_LabelBinding(None, None))
            continue
        reasons = []
        if re.search(r"\d", before[hit.end :]):
            reasons.append("value_not_next_to_label")
        if line_start + hit.start < cit.char_start:
            reasons.append("label_not_in_quote")
        options.append(_LabelBinding(before[hit.start : hit.end], hit, tuple(reasons)))
    return min(
        options,
        key=lambda b: (b.hit is None, bool(b.reasons), b.hit is None or b.hit.key != model_key),
    )


def _concept_reasons(b: _LabelBinding, name: str | None, model_key: str | None) -> list[str]:
    if b.hit is None:
        # No catalog label in front of the value: either the model named a concept the page does not show
        # here, or the measurement is not one we have codes for.
        return [f"concept_not_in_source:{name}"] if model_key else ["concept_not_in_catalog"]
    reasons = list(b.reasons)
    if model_key is not None and model_key != b.hit.key:
        reasons.append(f"concept_disagreement:llm={name},text={b.label}")
    return reasons


def _measurement_safety_reasons(page: PageText, cit: Citation, span_text: str) -> list[str]:
    """Deterministic safety flags matching the rules channel (specimen quality, historical, targets)."""
    out: list[str] = []
    quality = specimen_quality_problem(span_text)
    if quality is None and (ln := line_at(page, cit.char_start)) is not None:
        after = ln.text[min(cit.char_end, ln.end) - ln.start :]
        quality = specimen_quality_problem(after)
    if quality:
        out.append(quality)
    ctx_reason = measurement_context(page, cit.char_start, cit.char_end)
    if ctx_reason:
        out.append(ctx_reason)
    return out


def _measurement_findings(
    document_id: str,
    page: PageText,
    raw: RawExtraction,
    attrs: dict[str, str],
    cit: Citation,
    span_text: str,
    effective: str | None,
    reasons_in: list[str],
) -> tuple[list[Finding], str | None]:
    """Returns (findings, rejection message).

    The value, the unit and what was measured (the concept, hence the code) all come from the page; the
    model's `name` and `unit` are only checked against it and kept in `attributes`."""
    value = attrs.get("value", "").strip()
    name = attrs.get("name")
    unit_attr = attrs.get("unit", "").strip() or None
    # The model sometimes puts the unit in the value ("0.04 mcg/kg/min"). Split it; the number must still be
    # in the source span and the unit still goes through the unit check below.
    with_unit = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([A-Za-zµμ%].*)", value)
    if with_unit:
        value = with_unit[1]
        unit_attr = unit_attr or with_unit[2].strip()

    if not value:
        st, rs = _status([*reasons_in, "value_missing"])
        return [
            _measurement(document_id, page, raw, cit, name, None, None, None, None, effective, st, rs, attrs)
        ], None

    safety_reasons = _measurement_safety_reasons(page, cit, span_text)
    model_key = _model_concept_key(name)
    unit_on_page = unit_attr if unit_attr and _unit_in_span(unit_attr, span_text) else None

    # Blood pressure "120/80" -> systolic + diastolic.
    bp = re.fullmatch(r"(\d{2,3})\s*/\s*(\d{2,3})", value)
    if bp:
        starts = _value_starts(cit, span_text, _bp_pattern(bp[1], bp[2]))
        if not starts:
            return (
                [],
                f"LLM value {value!r} for {raw.text!r} is not in the matched text {span_text!r}; rejected.",
            )
        b = _bind_label(page, cit, starts, model_key)
        concept_reasons = _concept_reasons(b, name, model_key)
        is_bp = b.hit is not None and b.hit.concept is None
        if b.hit is not None and not is_bp:
            concept_reasons.append(f"pair_of_values_for_label:{b.label}")
        unit_reasons = _unit_reasons(unit_attr, span_text, "mm[Hg]") if is_bp else []
        out = []
        for comp, bp_coding, v in (
            ("systolic", catalog.SYSTOLIC_BP, bp[1]),
            ("diastolic", catalog.DIASTOLIC_BP, bp[2]),
        ):
            st, rs = _status([*reasons_in, *concept_reasons, *unit_reasons, *safety_reasons])
            out.append(
                _measurement(
                    document_id,
                    page,
                    raw,
                    cit,
                    f"{b.label or name or 'blood pressure'} ({comp})",
                    bp_coding if is_bp else None,
                    v,
                    unit_on_page,
                    "mm[Hg]" if is_bp else None,
                    effective,
                    st,
                    rs,
                    attrs,
                    key_suffix=comp,
                    kind=FindingKind.VITAL if is_bp else None,
                )
            )
        return out, None

    starts = (
        _value_starts(cit, span_text, _number_pattern(value)) if re.fullmatch(r"\d+(?:\.\d+)?", value) else []
    )
    if not starts:
        return (
            [],
            f"LLM value {value!r} for {raw.text!r} is not a number in the matched text "
            f"{span_text!r}; rejected.",
        )

    b = _bind_label(page, cit, starts, model_key)
    reasons = [*reasons_in, *safety_reasons, *_concept_reasons(b, name, model_key)]
    concept = b.hit.concept if b.hit is not None else None
    if b.hit is not None and concept is None:
        reasons.append("single_value_for_blood_pressure_label")
    # A unit the model added that is not on the page: acceptable only if it is the concept's inherent unit.
    inherent_ucum = concept.default_ucum if concept is not None else None
    if unit_attr and not unit_on_page and not (inherent_ucum and catalog.to_ucum(unit_attr) == inherent_ucum):
        reasons.append(f"unit_not_in_source:{unit_attr}")
    coding: Coding | None = None
    ucum: str | None = catalog.to_ucum(unit_on_page) if unit_on_page else None
    if concept is not None:  # (no concept: the binding reasons above already send it to review)
        ucum = ucum if unit_on_page else concept.default_ucum
        if unit_on_page and ucum is None:
            reasons.append(f"unit_not_supported:{unit_on_page}")
        elif ucum is None:
            reasons.append("unit_missing")
        else:
            coding = concept.codes_by_ucum.get(ucum)
            if coding is None:
                reasons.append(f"unit_not_supported_for_concept:{unit_on_page}")
    st, rs = _status(reasons)
    return [
        _measurement(
            document_id,
            page,
            raw,
            cit,
            b.label or name,
            coding,
            value,
            unit_on_page,
            ucum,
            effective,
            st,
            rs,
            attrs,
            kind=concept.kind if concept is not None else None,
        )
    ], None


def _unit_reasons(unit_attr: str | None, span_text: str, inherent_ucum: str) -> list[str]:
    if unit_attr and not _unit_in_span(unit_attr, span_text) and catalog.to_ucum(unit_attr) != inherent_ucum:
        return [f"unit_not_in_source:{unit_attr}"]
    return []


def _measurement(
    document_id: str,
    page: PageText,
    raw: RawExtraction,
    cit: Citation,
    name: str | None,
    coding: Coding | None,
    value: str | None,
    unit: str | None,
    ucum: str | None,
    effective: str | None,
    status: FindingStatus,
    reason: str | None,
    attrs: dict[str, str],
    key_suffix: str = "",
    kind: FindingKind | None = None,
) -> Finding:
    """`kind` (lab or vital) is the page concept's; the model's class is used only when there is no concept.
    If they differ, the model's class is kept in attributes (e.g. it called "Temp 38.8 C" a lab)."""
    llm_kind = CLASS_TO_KIND[raw.cls]
    kind = kind or llm_kind
    if kind is not llm_kind:
        attrs = {**attrs, "llm_class": raw.cls}
    key = (
        f"llm:{(coding.code if coding else _norm(name or raw.text))}{':' + key_suffix if key_suffix else ''}"
    )
    return Finding(
        finding_id=finding_id(document_id, page.page_number, cit.char_start, cit.char_end, kind, key),
        kind=kind,
        label=(name or raw.text).strip(),
        code=coding,
        value=float(value) if value else None,
        value_text=value,
        unit=unit,
        unit_ucum=ucum,
        effective_time=effective,
        citations=[cit],
        status=status,
        status_reason=reason,
        attributes=attrs,
    )


def _diagnosis_finding(
    document_id: str,
    page: PageText,
    raw: RawExtraction,
    attrs: dict[str, str],
    cit: Citation,
    effective: str | None,
    reasons_in: list[str],
) -> Finding:
    reasons = list(reasons_in)
    # The concept and its context come from the page. Context is read around the condition words, not the
    # whole quote: if the model quoted "No evidence of pneumonia", the negation must still be seen.
    term = catalog.find_diagnosis_term(cit.quote)
    concept = term.concept if term is not None else None
    m_start = cit.char_start + term.start if term is not None else cit.char_start
    m_end = cit.char_start + term.end if term is not None else cit.char_end
    ctx = detect_context(page, m_start, m_end)
    llm_pol = attrs.get("polarity", "affirmed").lower()
    llm_exp = attrs.get("experiencer", "patient").lower()
    llm_cert = attrs.get("certainty", "certain").lower()
    for key, llm_v, text_v in (
        ("polarity", llm_pol, ctx.polarity.value),
        ("experiencer", llm_exp, ctx.experiencer.value),
        ("certainty", llm_cert, ctx.certainty.value),
    ):
        if llm_v in CONTEXT_VALUES[key] and llm_v != text_v:
            reasons.append(f"context_disagreement:{key}(llm={llm_v},text={text_v})")
    if ctx.experiencer is Experiencer.FAMILY:
        reasons.append("family_history_mention")
    elif ctx.historical:
        reasons.append("historical_mention")
    elif ctx.certainty is Certainty.SUSPECTED and ctx.polarity is Polarity.AFFIRMED:
        reasons.append("uncertain_mention")
    elif (
        ctx.polarity is Polarity.NEGATED
        and (ln := line_at(page, m_start)) is not None
        and (qualifier := negated_qualifier(ln, m_start - ln.start))
    ):
        reasons.append("qualified_term_negated")
        attrs = {**attrs, "qualifier": qualifier}

    if concept is None:
        reasons.append("concept_not_in_catalog")
    st, rs = _status(reasons)
    key = f"llm:{concept.key if concept else _norm(raw.text)}"
    return Finding(
        finding_id=finding_id(
            document_id, page.page_number, cit.char_start, cit.char_end, FindingKind.DIAGNOSIS, key
        ),
        kind=FindingKind.DIAGNOSIS,
        label=page.text[m_start:m_end],
        code=concept.codings[0] if concept and concept.codings else None,
        effective_time=effective,
        # Fields carry the deterministic context; the model's labels are kept in attributes for review.
        polarity=ctx.polarity,
        experiencer=ctx.experiencer,
        certainty=ctx.certainty,
        citations=[cit],
        status=st,
        status_reason=rs,
        attributes=attrs,
    )


# Words that state each medication status. A status the model gives must be stated by one of its words in the
# sentence quoted, or the finding goes to review: "ordered" must never become "given".
MED_STATUS_WORDS: dict[str, str] = {
    "given": (
        r"given|administered|received|infused|started|initiated|restarted|bolus(?:ed)?|pushed|loading dose"
    ),
    "ordered": r"ordered|order(?:s)?",
    "continued": r"continued?|continues|remains on|still on",
    "held": r"held|hold(?:ing)?",
    "discontinued": r"discontinued|stopped|off",
    "planned": r"plan(?:ned)?|will|to (?:start|begin|give)|consider",
    "not_given": r"not given|refused|declined|missed|omitted",
}
_DOSE = re.compile(r"(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>[A-Za-z][A-Za-z/]*)")


def _sentence_around(page: PageText, start: int, end: int) -> str:
    for s, e in sentence_spans(page):
        if s <= start < e:
            return page.text[s : max(e, end)]
    return page.text[start:end]


def _medication_finding(
    document_id: str,
    page: PageText,
    raw: RawExtraction,
    attrs: dict[str, str],
    cit: Citation,
    effective: str | None,
    reasons_in: list[str],
) -> Finding:
    """The drug comes from the page (catalog term in the quote), the dose and route must be written in the
    quote, and the model's status must be stated in the sentence. Only "given" can be accepted."""
    reasons = list(reasons_in)
    quote = page.text[cit.char_start : cit.char_end]
    term = catalog.find_medication_term(quote)
    if term is None:
        reasons.append("concept_not_in_catalog")

    value: float | None = None
    value_text = unit = ucum = None
    dose = attrs.get("dose")
    if dose:
        dm = _DOSE.search(dose)
        if dm and _norm(dose) in _norm(quote):
            value, value_text, unit = float(dm["value"]), dm["value"], dm["unit"]
            ucum = catalog.dose_to_ucum(unit)
        else:
            reasons.append("dose_not_in_source")
    route = attrs.get("route")
    if route and not re.search(rf"(?<![A-Za-z]){re.escape(route)}(?![A-Za-z])", quote, re.I):
        reasons.append("route_not_in_source")

    status = attrs.get("status", "").lower()
    sentence = _sentence_around(page, cit.char_start, cit.char_end)
    words = MED_STATUS_WORDS.get(status)
    if not status:
        reasons.append("status_not_stated")
    elif words is None or not re.search(rf"(?<![A-Za-z])(?:{words})(?![A-Za-z])", sentence, re.I):
        reasons.append(f"status_not_in_source:{status}")
    elif status != "given":
        reasons.append(f"medication_not_administered:{status}")

    st, rs = _status(reasons)
    key = f"llm:{term.concept.key if term else _norm(raw.text)}"
    return Finding(
        finding_id=finding_id(
            document_id, page.page_number, cit.char_start, cit.char_end, FindingKind.MEDICATION, key
        ),
        kind=FindingKind.MEDICATION,
        label=quote[term.start : term.end] if term else cit.quote,
        code=term.concept.codings[0] if term and term.concept.codings else None,
        value=value,
        value_text=value_text,
        unit=unit,
        unit_ucum=ucum,
        effective_time=effective,
        citations=[cit],
        status=st,
        status_reason=rs,
        attributes=attrs,
    )


# Words that state each procedure status; as for medications, the model's status must be stated in the
# sentence quoted. Only "performed" can be accepted.
PROC_STATUS_WORDS: dict[str, str] = {
    "performed": r"placed|inserted|performed|done|completed|intubated|underwent|s/p|status post",
    "planned": r"plan(?:ned)?|will|to be (?:placed|inserted|performed|done)|consider(?:ing)?|scheduled",
    "ordered": r"ordered|order(?:s)?|requested",
    "canceled": r"cancell?ed|deferred|aborted",
    "declined": r"declined|refused",
    "historical": r"history of|prior|previous(?:ly)?|in \d{4}",
}


def _procedure_finding(
    document_id: str,
    page: PageText,
    raw: RawExtraction,
    attrs: dict[str, str],
    cit: Citation,
    effective: str | None,
    reasons_in: list[str],
) -> Finding:
    """The procedure comes from the page (catalog term in the quote) and the model's status must be stated in
    the sentence. Only "performed" can be accepted; planned, ordered, canceled... go to review."""
    reasons = list(reasons_in)
    quote = page.text[cit.char_start : cit.char_end]
    term = catalog.find_procedure_term(quote)
    if term is None:
        reasons.append("concept_not_in_catalog")
    status = attrs.get("status", "").lower()
    sentence = _sentence_around(page, cit.char_start, cit.char_end)
    words = PROC_STATUS_WORDS.get(status)
    if not status:
        reasons.append("status_not_stated")
    elif words is None or not re.search(rf"(?<![A-Za-z])(?:{words})(?![A-Za-z])", sentence, re.I):
        reasons.append(f"status_not_in_source:{status}")
    elif status != "performed":
        reasons.append(f"procedure_not_performed:{status}")

    st, rs = _status(reasons)
    key = f"llm:{term.concept.key if term else _norm(raw.text)}"
    return Finding(
        finding_id=finding_id(
            document_id, page.page_number, cit.char_start, cit.char_end, FindingKind.PROCEDURE, key
        ),
        kind=FindingKind.PROCEDURE,
        label=quote[term.start : term.end] if term else cit.quote,
        code=term.concept.codings[0] if term and term.concept.codings else None,
        effective_time=effective,
        citations=[cit],
        status=st,
        status_reason=rs,
        attributes=attrs,
    )


def _other_finding(
    document_id: str,
    page: PageText,
    raw: RawExtraction,
    kind: FindingKind,
    attrs: dict[str, str],
    cit: Citation,
    effective: str | None,
    reasons_in: list[str],
) -> Finding:
    # No terminology catalog for this kind yet: kept for review, never auto-converted.
    st, rs = _status([*reasons_in, "no_terminology_for_kind"])
    return Finding(
        finding_id=finding_id(
            document_id, page.page_number, cit.char_start, cit.char_end, kind, f"llm:{_norm(raw.text)}"
        ),
        kind=kind,
        label=cit.quote,
        effective_time=effective,
        citations=[cit],
        status=st,
        status_reason=rs,
        attributes=attrs,
    )
