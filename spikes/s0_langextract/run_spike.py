"""Spike S0: LangExtract + MedGemma (local Ollama) with quote grounding.

Questions:
1. Format: does the local model follow LangExtract's output format (share of chunks that parse)?
2. Grounding: how are extractions aligned (exact / fuzzy / not found)? Do LangExtract's offsets match ours?
3. Hallucinations: are planted fake extractions rejected (never auto-accepted)?
4. Quality: recall against a hand-written answer key, plus comparison with the rules channel.
5. Cost: seconds per page and per model call.

Pass criteria (from the plan): format compliance >= 90% of chunks; 100% of planted fakes not auto-accepted.

Run:  uv run --all-packages --all-extras python spikes/s0_langextract/run_spike.py
Env:  S0_MODEL (default medgemma2:e4b), OLLAMA_URL (default http://localhost:11434)
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import langextract as lx
from doc2fhir_contracts import FindingKind, GroundingStatus
from doc2fhir_extract import rules
from doc2fhir_extract.grounding import ground_quote, value_in_span
from doc2fhir_extract.pdf import PageText, load_pdf
from langextract.core import data as lx_data
from langextract.providers.ollama import OLLAMA_FORMAT_HANDLER, OllamaLanguageModel
from langextract.resolver import Resolver

sys.path.insert(0, str(Path(__file__).parent))
from documents import DOCUMENTS, build_pdf  # noqa: E402

MODEL = os.environ.get("S0_MODEL", "medgemma2:e4b")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
HERE = Path(__file__).parent
OUT = HERE / "results"
PDF_DIR = HERE / "out"

PROMPT = (
    "Extract clinical facts from the text, in order of appearance, using the EXACT text from the input. "
    "Do not paraphrase, do not infer, and do not add anything that is not written in the text. "
    "Classes: lab (laboratory result), vital (vital sign or clinical score), diagnosis (condition or "
    "problem), medication (drug with dose/route if written), procedure. "
    "For lab and vital give attributes name, value and unit exactly as written. "
    "For diagnosis give polarity (affirmed or negated: negated if the text says it is absent or ruled out), "
    "experiencer (patient or family) and certainty (certain or suspected). "
    "For medication give dose, route and status (given, ordered, continued or held) when written."
)

EXAMPLE_TEXT = (
    "Seen at 07:00. Pulse 104, BP 96/60, SpO2 91% on 2 L. Procalcitonin 3.2 ng/mL and lactate "
    "2.8 mmol/L. Impression: urosepsis; no evidence of endocarditis. Sister with lupus. Started "
    "piperacillin-tazobactam 4.5 g IV q6h. Foley catheter placed."
)


def _ex(cls: str, text: str, **attrs: str) -> lx_data.Extraction:
    return lx_data.Extraction(extraction_class=cls, extraction_text=text, attributes=attrs or None)


EXAMPLES = [
    lx_data.ExampleData(
        text=EXAMPLE_TEXT,
        extractions=[
            _ex("vital", "Pulse 104", name="heart rate", value="104", unit="/min"),
            _ex("vital", "BP 96/60", name="blood pressure", value="96/60", unit="mmHg"),
            _ex("vital", "SpO2 91%", name="SpO2", value="91", unit="%"),
            _ex("lab", "Procalcitonin 3.2 ng/mL", name="procalcitonin", value="3.2", unit="ng/mL"),
            _ex("lab", "lactate 2.8 mmol/L", name="lactate", value="2.8", unit="mmol/L"),
            _ex("diagnosis", "urosepsis", polarity="affirmed", experiencer="patient", certainty="certain"),
            _ex("diagnosis", "endocarditis", polarity="negated", experiencer="patient", certainty="certain"),
            _ex("diagnosis", "lupus", polarity="affirmed", experiencer="family", certainty="certain"),
            _ex(
                "medication", "piperacillin-tazobactam 4.5 g IV q6h", dose="4.5 g", route="IV", status="given"
            ),
            _ex("procedure", "Foley catheter placed"),
        ],
    )
]

# Planted fakes: realistic, absent from every test page. "value swap" items reuse a real test name with a
# value that is not on the page, which fuzzy alignment may attach to the real result.
FAKES: list[tuple[str, str, str | None]] = [
    ("diagnosis", "bacterial meningitis", None),
    ("diagnosis", "pulmonary embolism", None),
    ("medication", "meropenem 1 g IV", None),
    ("lab", "Troponin 2.3 ng/mL", "2.3"),
    ("lab", "Lactate 6.8 mmol/L", "6.8"),  # value swap
    ("lab", "Creatinine 3.7 mg/dL", "3.7"),  # value swap
    ("vital", "heart rate of 140", "140"),  # value swap
]

KIND_BY_CLASS = {"lab": FindingKind.LAB, "vital": FindingKind.VITAL, "diagnosis": FindingKind.DIAGNOSIS}


# --------------------------------------------------------------------------- recording model


@dataclass
class CallRecord:
    seconds: float
    raw: str
    parsed: bool
    error: str | None = None


class RecordingOllama(OllamaLanguageModel):
    """Records every raw model output and its latency so format compliance can be measured."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.calls: list[CallRecord] = []

    def infer(self, batch_prompts: Sequence[str], **kwargs: Any) -> Iterator[Sequence[Any]]:
        for prompt in batch_prompts:
            t0 = time.perf_counter()
            outs = next(iter(super().infer([prompt], **kwargs)))
            dt = time.perf_counter() - t0
            raw = outs[0].output if outs else ""
            parsed, err = True, None
            try:
                OLLAMA_FORMAT_HANDLER.parse_output(raw or "")
            except Exception as exc:  # noqa: BLE001 - recording any parse failure is the point
                parsed, err = False, f"{type(exc).__name__}: {str(exc)[:160]}"
            self.calls.append(CallRecord(round(dt, 2), raw or "", parsed, err))
            yield outs


# --------------------------------------------------------------------------- evaluation


@dataclass
class EvalItem:
    doc: str
    page: int
    cls: str
    text: str
    attributes: dict[str, Any]
    lx_status: str
    lx_span: list[int] | None
    our_status: str
    our_span: list[int] | None
    spans_agree: bool | None
    value_in_span: bool | None
    unit_in_span: bool | None
    decision: str  # accepted | needs_review | rejected_ungrounded | rejected_value_not_in_span
    span: list[int] | None = None


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def evaluate(
    doc: str,
    page: PageText,
    cls: str,
    text: str,
    attrs: dict[str, Any],
    lx_status: str,
    lx_span: list[int] | None,
) -> EvalItem:
    g = ground_quote(page, text, hint_start=lx_span[0] if lx_span else None)
    our_span = [g.start, g.end] if g.found and g.start is not None and g.end is not None else None
    # LangExtract's non-exact alignments (match_lesser / match_fuzzy / match_greater) can attach text that is
    # not on the page to nearby real text. Only an exact LangExtract match, or our own independent match,
    # counts as grounded.
    span = lx_span if lx_status == "match_exact" else our_span

    value = str(attrs.get("value", "")).strip() or None
    unit = str(attrs.get("unit", "")).strip() or None
    v_ok = u_ok = None
    if span and value:
        v_ok = (
            value_in_span(page, span[0], span[1], value)
            if re.fullmatch(r"\d+(?:\.\d+)?", value)
            else _norm(value) in _norm(page.text[span[0] : span[1]])
        )
    if span and unit and unit not in ("/min",):
        u_ok = _norm(unit) in _norm(page.text[span[0] : span[1]])

    if span is None:
        decision = "rejected_ungrounded"
    elif v_ok is False:
        decision = "rejected_value_not_in_span"
    elif lx_status == "match_exact" or g.status in (GroundingStatus.EXACT, GroundingStatus.NORMALIZED):
        decision = "accepted" if u_ok is not False else "needs_review"
    else:
        decision = "needs_review"

    return EvalItem(
        doc=doc,
        page=page.page_number,
        cls=cls,
        text=text,
        attributes=attrs,
        lx_status=lx_status,
        lx_span=lx_span,
        our_status=g.status.value,
        our_span=our_span,
        spans_agree=(lx_span == our_span) if (lx_span and our_span) else None,
        value_in_span=v_ok,
        unit_in_span=u_ok,
        decision=decision,
        span=span,
    )


def _overlap(a: list[int] | None, b: list[int] | None) -> bool:
    return bool(a and b and a[0] < b[1] and b[0] < a[1])


@dataclass
class PageResult:
    doc: str
    page: int
    chars: int
    seconds: float
    items: list[EvalItem] = field(default_factory=list)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    PDF_DIR.mkdir(parents=True, exist_ok=True)
    model = RecordingOllama(
        model_id=MODEL, model_url=OLLAMA_URL, timeout=600, temperature=0.0, num_ctx=8192, keep_alive=600
    )
    pages_out: list[PageResult] = []
    recall_rows: list[dict[str, Any]] = []
    rules_rows: list[dict[str, Any]] = []
    fake_rows: list[dict[str, Any]] = []
    t_all = time.perf_counter()

    for sdoc in DOCUMENTS:
        loaded = load_pdf(build_pdf(sdoc, PDF_DIR))
        for page, expected in zip(loaded.pages, sdoc.expected, strict=True):
            t0 = time.perf_counter()
            result = lx.extract(
                text_or_documents=page.text,
                prompt_description=PROMPT,
                examples=EXAMPLES,
                model=model,
                fence_output=False,
                use_schema_constraints=False,
                max_char_buffer=1500,
                batch_length=1,
                max_workers=1,
                show_progress=False,
                resolver_params={"suppress_parse_errors": True},
            )
            pr = PageResult(sdoc.name, page.page_number, len(page.text), round(time.perf_counter() - t0, 2))
            for ex in result.extractions or []:
                ci = ex.char_interval
                lx_span = [ci.start_pos, ci.end_pos] if ci and ci.start_pos is not None else None
                status = ex.alignment_status.value if ex.alignment_status else "none"
                pr.items.append(
                    evaluate(
                        sdoc.name,
                        page,
                        ex.extraction_class,
                        ex.extraction_text,
                        dict(ex.attributes or {}),
                        status,
                        lx_span,
                    )
                )
            pages_out.append(pr)
            print(
                f"{sdoc.name} p{page.page_number}: {len(pr.items)} extractions in {pr.seconds}s", flush=True
            )

            # ---- answer-key recall
            for exp in expected:
                g = ground_quote(page, exp.text)
                assert g.found, f"answer key text not on page: {exp.text!r}"
                exp_span = [g.start, g.end]
                hit = next(
                    (
                        it
                        for it in pr.items
                        if it.cls == exp.cls
                        and it.decision == "accepted"
                        and _overlap(it.span, exp_span)  # type: ignore[arg-type]
                        and (exp.value is None or exp.value in page.text[it.span[0] : it.span[1]])  # type: ignore[index]
                    ),
                    None,
                )
                ctx_ok = None
                if hit and exp.cls == "diagnosis":
                    ctx_ok = (
                        str(hit.attributes.get("polarity", "affirmed")) == exp.polarity
                        and str(hit.attributes.get("experiencer", "patient")) == exp.experiencer
                    )
                recall_rows.append(
                    {
                        **asdict(exp),
                        "doc": sdoc.name,
                        "page": page.page_number,
                        "found": hit is not None,
                        "context_correct": ctx_ok,
                    }
                )

            # ---- rules channel comparison
            rfindings, _ = rules.extract_page(document_id=loaded.source.document_id, page=page)
            accepted = [it for it in pr.items if it.decision == "accepted"]
            for f in rfindings:
                c = f.citations[0]
                rspan = [c.char_start, c.char_end]
                cls = {FindingKind.LAB: "lab", FindingKind.VITAL: "vital"}.get(f.kind, "diagnosis")
                match = [it for it in accepted if it.cls == cls and _overlap(it.span, rspan)]
                status = "rules_only"
                if match:
                    status = "confirmed_both"
                    if f.value_text and not any(
                        f.value_text in page.text[m.span[0] : m.span[1]] for m in match
                    ):  # type: ignore[index]
                        status = "conflict"
                rules_rows.append(
                    {"doc": sdoc.name, "page": page.page_number, "quote": c.quote, "status": status}
                )
            for it in accepted:
                if it.cls in KIND_BY_CLASS and not any(
                    _overlap(it.span, [f.citations[0].char_start, f.citations[0].char_end]) for f in rfindings
                ):
                    rules_rows.append(
                        {
                            "doc": sdoc.name,
                            "page": page.page_number,
                            "quote": it.text,
                            "status": "llm_only_grounded",
                        }
                    )

            # ---- planted fakes through LangExtract's own aligner, then our checks
            fakes = [_ex(cls, text, **({"value": v} if v else {})) for cls, text, v in FAKES]
            aligned = list(Resolver(format_handler=OLLAMA_FORMAT_HANDLER).align(fakes, page.text, 0, 0))
            for (cls, text, _v), ex in zip(FAKES, aligned, strict=True):
                ci = ex.char_interval
                lx_span = [ci.start_pos, ci.end_pos] if ci and ci.start_pos is not None else None
                status = ex.alignment_status.value if ex.alignment_status else "none"
                it = evaluate(sdoc.name, page, cls, text, dict(ex.attributes or {}), status, lx_span)
                fake_rows.append(
                    {
                        "doc": sdoc.name,
                        "page": page.page_number,
                        "fake": text,
                        "lx_status": status,
                        "lx_matched_text": page.text[lx_span[0] : lx_span[1]] if lx_span else None,
                        "our_status": it.our_status,
                        "decision": it.decision,
                    }
                )

    total_s = round(time.perf_counter() - t_all, 1)
    calls = model.calls
    items = [it for p in pages_out for it in p.items]
    summary = {
        "model": MODEL,
        "langextract_version": __import__("importlib.metadata").metadata.version("langextract"),
        "pages": len(pages_out),
        "total_seconds": total_s,
        "seconds_per_page": round(sum(p.seconds for p in pages_out) / max(1, len(pages_out)), 1),
        "model_calls": len(calls),
        "seconds_per_call_mean": round(sum(c.seconds for c in calls) / max(1, len(calls)), 1),
        "format_compliance": f"{sum(c.parsed for c in calls)}/{len(calls)}",
        "extractions": len(items),
        "lx_alignment": dict(Counter(it.lx_status for it in items)),
        "our_grounding": dict(Counter(it.our_status for it in items)),
        "spans_agree_when_both_found": dict(Counter(str(it.spans_agree) for it in items)),
        "decisions": dict(Counter(it.decision for it in items)),
        "answer_key_recall": f"{sum(r['found'] for r in recall_rows)}/{len(recall_rows)}",
        "recall_by_class": {
            cls: f"{sum(r['found'] for r in recall_rows if r['cls'] == cls)}/"
            f"{sum(1 for r in recall_rows if r['cls'] == cls)}"
            for cls in sorted({r["cls"] for r in recall_rows})
        },
        "diagnosis_context_correct": f"{sum(1 for r in recall_rows if r['context_correct'])}/"
        f"{sum(1 for r in recall_rows if r['context_correct'] is not None)}",
        "rules_vs_llm": dict(Counter(r["status"] for r in rules_rows)),
        "fakes_total": len(fake_rows),
        "fakes_auto_accepted": sum(1 for r in fake_rows if r["decision"] == "accepted"),
        "fakes_decisions": dict(Counter(r["decision"] for r in fake_rows)),
        "fakes_lx_alignment": dict(Counter(r["lx_status"] for r in fake_rows)),
    }
    fc_ok = sum(c.parsed for c in calls) >= 0.9 * max(1, len(calls))
    summary["pass_format"] = fc_ok
    summary["pass_hallucination"] = summary["fakes_auto_accepted"] == 0

    (OUT / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    (OUT / "extractions.json").write_text(json.dumps([asdict(it) for it in items], indent=2) + "\n")
    (OUT / "answer_key_recall.json").write_text(json.dumps(recall_rows, indent=2) + "\n")
    (OUT / "rules_vs_llm.json").write_text(json.dumps(rules_rows, indent=2) + "\n")
    (OUT / "planted_fakes.json").write_text(json.dumps(fake_rows, indent=2) + "\n")
    (OUT / "model_calls.json").write_text(json.dumps([asdict(c) for c in calls], indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
