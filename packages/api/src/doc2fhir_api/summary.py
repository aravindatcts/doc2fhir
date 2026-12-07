"""Clinical-course summary written by a model from the patient timeline, checked sentence by sentence.

The model sees only the timeline's events (never the PDF), each with a short id. It must return sentences,
each citing the event ids it is based on. A sentence is kept only if the checker can trace it to those events
(decision 0008, extending 0002/0006 to generated text):

- it cites at least one event, and every cited id exists;
- every number, time ("06:30") and date ("11/09") in it appears in the cited events (their values, units,
  labels, times or page quotes);
- every clinical concept it names (a catalog test, diagnosis, drug or procedure) is one of the cited events'.

Rejected sentences are returned with their reasons and never shown as part of the summary. The checker cannot
verify wording such as "improved" or "resolved"; the UI says the text is model-written and shows the cited
events next to each sentence.
"""

from __future__ import annotations

import json
import re
import urllib.request
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from doc2fhir_extract import catalog
from pydantic import BaseModel, Field

from doc2fhir_api.timeline import TimelineEvent, TimelineResponse

SummaryLLM = Callable[[str], str]  # prompt -> raw model text (JSON expected)
SummaryStatus = Literal["ok", "no_grounded_sentences", "model_error", "model_output_not_parsed", "no_events"]

MAX_EVENTS = 300
MAX_CITED = 12
NOTICE = (
    "Written by a language model from the timeline events only. Each sentence was checked: its numbers, "
    "times, dates and named tests, drugs, diagnoses and procedures appear in the events it cites. Wording "
    "such as 'improved' is not checked; read the cited events."
)


class SummarySentence(BaseModel):
    text: str
    event_ids: list[str]  # timeline event ids ("Observation/d2f-…")
    accepted: bool
    reasons: list[str] = Field(default_factory=list)


class ClinicalSummary(BaseModel):
    run_id: str
    status: SummaryStatus
    model: str | None = None
    generated_at: str
    sentences: list[SummarySentence] = Field(default_factory=list)
    accepted: int = 0
    rejected: int = 0
    events_in_prompt: int = 0
    error: str | None = None
    notice: str = NOTICE


# --------------------------------------------------------------------------- prompt


PROMPT_HEAD = """You are writing the clinical course of a hospital stay for a clinician, from a list of
timeline events extracted from the patient's chart. Use ONLY these events.

Rules:
- Write 4 to 8 short sentences in time order: presentation, key results, treatments and procedures, moves
  between units, and the latest state shown by the events.
- Every sentence must list the ids of the events it is based on (1 to 12 ids).
- Copy numbers, units and times exactly as they appear in the events you cite. Do not calculate, round,
  convert or estimate anything (no durations, no totals, no averages).
- Name only tests, drugs, diagnoses and procedures that appear in the events you cite.
- Do not add diagnoses, causes, or recommendations that are not in the events.
- Reply with JSON only: {"sentences": [{"text": "...", "events": ["E1", "E7"]}]}

Events (id | time | kind | what | value | status/flag):
"""


@dataclass
class PromptEvents:
    lines: list[str]
    ids: dict[str, str]  # short id -> timeline event id
    events: dict[str, TimelineEvent]  # timeline event id -> event


def _when(e: TimelineEvent) -> str:
    t = (e.time or "").replace("T", " ")
    if e.time_precision in ("local_datetime", "datetime"):
        t = t[:16]
    if e.end:
        t += f" to {e.end.replace('T', ' ')[:16]}"
    return t


def _fact(e: TimelineEvent) -> tuple[Any, ...]:
    return (e.label.lower(), e.value, e.unit, e.time)


def select_events(timeline: TimelineResponse, max_events: int = MAX_EVENTS) -> list[TimelineEvent]:
    """Dated events, one per fact (the same value restated in several documents is one line). Over the cap,
    every non-measurement event is kept and each test keeps its first, last, lowest and highest values."""
    seen: set[tuple[Any, ...]] = set()
    events: list[TimelineEvent] = []
    for day in timeline.days:
        for e in day.events:
            if _fact(e) in seen:
                continue
            seen.add(_fact(e))
            events.append(e)
    if len(events) <= max_events:
        return events
    keep: set[str] = {e.id for e in events if e.resource_type != "Observation"}
    by_code: dict[str, list[TimelineEvent]] = defaultdict(list)
    for e in events:
        if e.resource_type == "Observation":
            by_code[e.code.code if e.code and e.code.code else e.label].append(e)
    for evs in by_code.values():
        numeric = [e for e in evs if isinstance(e.value, float)]
        picks = [evs[0], evs[-1]]
        if numeric:
            picks += [min(numeric, key=lambda e: e.value), max(numeric, key=lambda e: e.value)]  # type: ignore[arg-type,return-value]
        keep.update(e.id for e in picks)
    return [e for e in events if e.id in keep][:max_events]


def build_prompt(timeline: TimelineResponse, max_events: int = MAX_EVENTS) -> tuple[str, PromptEvents]:
    events = select_events(timeline, max_events)
    lines: list[str] = []
    ids: dict[str, str] = {}
    for i, e in enumerate(events, start=1):
        sid = f"E{i}"
        ids[sid] = e.id
        value = "" if e.value is None else f"{_num(e.value)} {e.unit or ''}".strip()
        flag = e.interpretation or (f"{e.flag} (outside printed range)" if e.flag else "")
        status = " ".join(x for x in (e.status or "", flag) if x)
        lines.append(f"{sid} | {_when(e)} | {e.category} | {e.label} | {value} | {status}".rstrip(" |"))
    return PROMPT_HEAD + "\n".join(lines) + "\n", PromptEvents(lines, ids, {e.id: e for e in events})


def _num(v: float | str) -> str:
    if isinstance(v, float):
        return f"{v:g}"
    return str(v)


# --------------------------------------------------------------------------- checking


_TIME = re.compile(r"(?<![\d:])(\d{1,2}):(\d{2})(?![\d:])")
_DATE = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?(?![\d/])")
_NUMBER = re.compile(r"(?<![\d.])\d+(?:\.\d+)?")


@dataclass(frozen=True)
class _Concept:
    key: str
    aliases: tuple[str, ...]
    codes: frozenset[str]


def _concepts() -> list[_Concept]:
    out = [
        _Concept(m.key, m.aliases, frozenset(c.code for c in m.codes_by_ucum.values()))
        for m in catalog.MEASUREMENTS
    ]
    for group in (catalog.DIAGNOSES, catalog.MEDICATIONS, catalog.PROCEDURES):
        out += [_Concept(c.key, c.aliases, frozenset(x.code for x in c.codings)) for c in group]
    return out


CONCEPTS = _concepts()


def _alias_regex(alias: str) -> re.Pattern[str]:
    words = r"\s+".join(re.escape(w).replace("'", "['’]") for w in alias.split())
    # short aliases (HR, MAP, AKI) only as written in capitals, so the words "map" or "hr" do not count
    flags = 0 if len(alias) <= 3 else re.I
    pattern = words.upper() if len(alias) <= 3 else words
    return re.compile(rf"(?<![A-Za-z]){pattern}(?![A-Za-z])", flags)


_ALIAS_RX = [(c, alias, _alias_regex(alias)) for c in CONCEPTS for alias in c.aliases]


def concepts_named(text: str) -> list[tuple[_Concept, str]]:
    """Catalog concepts named in `text`, in text order; a longer alias wins an overlap."""
    hits: list[tuple[int, int, _Concept, str]] = []
    for concept, _, rx in _ALIAS_RX:
        hits += [(m.start(), m.end(), concept, m.group(0)) for m in rx.finditer(text)]
    hits.sort(key=lambda h: (-(h[1] - h[0]), h[0]))
    taken: list[tuple[int, int, _Concept, str]] = []
    for s, e, concept, written in hits:
        if any(s < te and e > ts for ts, te, _, _ in taken):
            continue
        taken.append((s, e, concept, written))
    return [(concept, written) for _, _, concept, written in sorted(taken, key=lambda t: t[0])]


def _numbers_in(text: str) -> set[float]:
    return {float(n) for n in _NUMBER.findall(text)}


def _evidence(events: Iterable[TimelineEvent]) -> tuple[set[float], set[str], set[tuple[int, int]], str]:
    """Numbers, HH:MM times, (month, day) dates and lower-cased text of the cited events."""
    numbers: set[float] = set()
    times: set[str] = set()
    dates: set[tuple[int, int]] = set()
    texts: list[str] = []
    for e in events:
        if isinstance(e.value, float):
            numbers.add(e.value)
        parts = [
            e.label,
            str(e.value or ""),
            e.unit or "",
            e.code.display if e.code and e.code.display else "",
        ]
        parts += [c.quote or "" for c in e.citations]
        if e.reference_range and e.reference_range.text:
            parts.append(e.reference_range.text)
        for p in parts:
            numbers |= _numbers_in(p)
        for t in (e.time, e.end):
            if not t:
                continue
            if len(t) >= 10:
                y, m, d = int(t[:4]), int(t[5:7]), int(t[8:10])
                numbers |= {float(y), float(m), float(d)}
                dates.add((m, d))
            if len(t) >= 16 and t[10] == "T":
                hh, mm = t[11:13], t[14:16]
                times.add(f"{int(hh)}:{mm}")
                numbers |= {float(hh), float(mm)}
        texts.append(" ".join(parts).lower())
    return numbers, times, dates, " ".join(texts)


def check_sentence(text: str, cited: list[TimelineEvent]) -> list[str]:
    """Reasons to reject the sentence; empty when every checked fact is in the cited events."""
    if not text.strip():
        return ["empty_sentence"]
    if not cited:
        return ["no_cited_events"]
    numbers, times, dates, evidence_text = _evidence(cited)
    reasons: list[str] = []
    rest = text
    for m in _TIME.finditer(text):
        if f"{int(m[1])}:{m[2]}" not in times:
            reasons.append(f"time_not_in_cited_events:{m[0]}")
    rest = _TIME.sub(" ", rest)
    for m in _DATE.finditer(rest):
        if (int(m[1]), int(m[2])) not in dates:
            reasons.append(f"date_not_in_cited_events:{m[0]}")
    rest = _DATE.sub(" ", rest)
    for n in _NUMBER.findall(rest):
        if float(n) not in numbers:
            reasons.append(f"number_not_in_cited_events:{n}")
    cited_codes = {e.code.code for e in cited if e.code and e.code.code}
    for concept, written in concepts_named(text):
        if concept.codes & cited_codes:
            continue
        if any(_alias_regex(a).search(evidence_text) or a in evidence_text for a in concept.aliases):
            continue
        reasons.append(f"concept_not_in_cited_events:{written}")
    return reasons


# --------------------------------------------------------------------------- generation


def _load_json(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return None


def _parse(raw: str) -> list[dict[str, Any]] | None:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    data = _load_json(text)
    if data is None:
        # text around the JSON object ("Here is the summary: {...}"): take the outermost object
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            data = _load_json(text[start : end + 1])
    items = data.get("sentences") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return None
    return [x for x in items if isinstance(x, dict)]


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def summarize(
    timeline: TimelineResponse, llm: SummaryLLM, *, model: str | None = None, max_events: int = MAX_EVENTS
) -> ClinicalSummary:
    prompt, pe = build_prompt(timeline, max_events)

    def result(status: SummaryStatus, **kw: Any) -> ClinicalSummary:
        return ClinicalSummary(
            run_id=timeline.run_id,
            model=model,
            generated_at=_now(),
            events_in_prompt=len(pe.ids),
            status=status,
            **kw,
        )

    if not pe.ids:
        return result("no_events")
    try:
        raw = llm(prompt)
    except Exception as exc:  # noqa: BLE001 - reported to the caller, never raised to the UI
        return result("model_error", error=f"{type(exc).__name__}: {str(exc)[:300]}")
    items = _parse(raw)
    if items is None:
        return result("model_output_not_parsed", error=raw[:300] or "the model returned an empty answer")

    sentences: list[SummarySentence] = []
    for item in items:
        text = str(item.get("text") or "").strip()
        short = [str(x) for x in (item.get("events") or item.get("event_ids") or [])]
        unknown = [s for s in short if s not in pe.ids]
        event_ids = list(dict.fromkeys(pe.ids[s] for s in short if s in pe.ids))
        reasons = [f"unknown_event:{s}" for s in unknown]
        if len(event_ids) > MAX_CITED:
            reasons.append("too_many_cited_events")
        reasons += check_sentence(text, [pe.events[i] for i in event_ids])
        sentences.append(
            SummarySentence(text=text, event_ids=event_ids, accepted=not reasons, reasons=reasons)
        )
    accepted = sum(s.accepted for s in sentences)
    return result(
        "ok" if accepted else "no_grounded_sentences",
        sentences=sentences,
        accepted=accepted,
        rejected=len(sentences) - accepted,
    )


# --------------------------------------------------------------------------- model adapters


def _post_json(url: str, body: dict[str, Any], timeout_s: int) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        data: dict[str, Any] = json.loads(resp.read())
    return data


def ollama_llm(
    model: str,
    url: str = "http://localhost:11434",
    *,
    timeout_s: int = 600,
    num_ctx: int = 16384,
    num_predict: int = 4096,
) -> SummaryLLM:
    """Local Ollama, JSON-constrained, temperature 0, thinking off.

    Thinking models (MedGemma 2 has thinking on by default) put their reasoning in a separate `thinking`
    field; with thinking on, the reasoning can use the whole output budget and leave `response` empty. An
    empty answer is raised with Ollama's reason, so it is reported as `model_error` (not stored)."""

    def call(prompt: str) -> str:
        body = {
            "model": model,
            "prompt": prompt,
            "format": "json",
            "stream": False,
            "think": False,
            "options": {"temperature": 0, "num_ctx": num_ctx, "num_predict": num_predict},
        }
        out = _post_json(f"{url.rstrip('/')}/api/generate", body, timeout_s)
        text = str(out.get("response") or "")
        if not text.strip():
            raise RuntimeError(
                f"the model returned an empty answer (done_reason={out.get('done_reason')}, "
                f"{out.get('eval_count')} tokens generated, {len(out.get('thinking') or '')} characters of "
                "thinking)"
            )
        return text

    return call


def openai_llm(model: str, base_url: str, *, timeout_s: int = 600) -> SummaryLLM:
    """An OpenAI-compatible chat endpoint (e.g. vLLM), JSON-constrained, temperature 0."""

    def call(prompt: str) -> str:
        body = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0,
            "max_tokens": 2048,
            "response_format": {"type": "json_object"},
        }
        out = _post_json(f"{base_url.rstrip('/')}/chat/completions", body, timeout_s)
        choice = out["choices"][0]
        text = str(choice["message"].get("content") or "")
        if not text.strip():
            raise RuntimeError(
                f"the model returned an empty answer (finish_reason={choice.get('finish_reason')})"
            )
        return text

    return call
