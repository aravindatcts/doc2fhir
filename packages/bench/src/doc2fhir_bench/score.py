"""Score extraction arms against a synthetic chart's answer-key.json.

Arms (all replayed offline from recordings, so one model run gives every arm):
- rules:          the deterministic channel alone (doc2fhir before the LLM channel)
- llm_unguarded:  the model's raw extractions taken as they are (what you get without our grounding checks)
- llm_grounded:   the same extractions after our grounding (quote on the page, value in the quote, concept
                  from the page)
- hybrid:         the shipped pipeline: rules + grounded LLM, reconciled (`extract_document`)

Matching (one answer-key item <-> claims):
- labs and vitals: same page, same catalog concept, same value; the claim's cited span overlaps where the
  item's quote is on the page. One claim per item; a second claim on the same item is a duplicate. An item
  that must not be auto-accepted (a range, target, baseline, hemolyzed value) also matches an accepted claim
  inside its quote whatever value it took.
- diagnoses: one fact per page, concept and context (polarity, experiencer, certainty); every claim of it
  counts once. A claim with the right concept but another context is a context error.
- medications, procedures and encounter events: same page, the claim inside the item's quote (the MAR row),
  name matches.

Outcomes: an accepted claim is a true positive (tp), an unsafe acceptance (the item must go to review),
a false positive (fp: nothing on the page says this), or a duplicate. A claim kept for review is counted
as review burden; when it is a key item, that item is "surfaced" (found, but a person must confirm it).

Scope: the key is exhaustive for catalog labs, vitals and diagnoses only. A claim outside that scope that
matches no item (a medication in a note, "bacteremia", a vancomycin trough, urine output) is counted as
out of scope, never as a false positive.

The unguarded arm is matched without location (page, concept and value only): LangExtract's alignment of a
reworded quote can point at the wrong place although the value is right. This gives the model's raw output
the benefit of the doubt, so the safety the grounding adds is not overstated.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from typing import Any

from doc2fhir_contracts import (
    AnswerKeyDocument,
    AnswerKeyItem,
    Certainty,
    EdgeCaseTag,
    Experiencer,
    Finding,
    FindingKind,
    FindingsDocument,
    FindingStatus,
    Polarity,
)
from doc2fhir_extract import catalog
from doc2fhir_extract.llm import CLASS_TO_KIND, LLMConfig, RawExtraction, ground_raw_extractions
from doc2fhir_extract.pdf import LoadedDocument, load_pdf
from doc2fhir_extract.pipeline import extract_document
from doc2fhir_fhir.mapper import map_findings

from doc2fhir_bench.runs import Run

ARMS = ("rules", "llm_unguarded", "llm_grounded", "hybrid")
LLM_ARMS = ("llm_unguarded", "llm_grounded", "hybrid")
GROUPS = ("lab", "vital", "diagnosis", "medication", "procedure", "encounter")
CORE = ("lab", "vital", "diagnosis")  # what doc2fhir can auto-accept and convert to FHIR
PAGE_TYPES = ("flowsheet", "lab_report", "mar", "narrative")
# Edge cases about time handling, not extractable facts: not scored here.
NOT_SCORED = {EdgeCaseTag.MIXED_DATE_FORMAT, EdgeCaseTag.LATE_ENTRY}
BP_PANEL = "85354-9"
_REJECTED = {"llm_ungrounded_rejected": "not_on_page", "llm_value_not_in_source": "value_not_on_page"}
_MAR_STATUS = {
    "given": {"given"},
    "started": {"given"},
    "rate change": {"given", "continued"},
    "held": {"held", "not_given"},
    "discontinued": {"discontinued"},
    "stopped": {"discontinued"},
    "due": {"planned", "ordered"},
}

Span = tuple[int, int]
Context = tuple[Polarity, Experiencer, Certainty]


def _code_to_concept() -> dict[str, str]:
    out: dict[str, str] = {}
    for m in catalog.MEASUREMENTS:
        for coding in m.codes_by_ucum.values():
            out[coding.code] = m.key
    out[catalog.SYSTOLIC_BP.code] = "bp_systolic"
    out[catalog.DIASTOLIC_BP.code] = "bp_diastolic"
    for d in catalog.DIAGNOSES:
        for coding in d.codings:
            out[coding.code] = d.key
    return out


CODE_TO_CONCEPT = _code_to_concept()
_KIND_OF_CONCEPT = {m.key: m.kind for m in catalog.MEASUREMENTS} | {
    "bp_systolic": FindingKind.VITAL,
    "bp_diastolic": FindingKind.VITAL,
}


def page_type(text: str) -> str:
    """flowsheet / lab_report / mar / narrative, from the page's title lines."""
    head = "\n".join(text.splitlines()[:4]).upper()
    if "FLOWSHEET" in head:
        return "flowsheet"
    if "LABORATORY" in head:
        return "lab_report"
    if "MEDICATION ADMINISTRATION" in head:
        return "mar"
    return "narrative"


def quote_spans(text: str, quote: str) -> list[Span]:
    pattern = r"\s+".join(re.escape(w) for w in quote.split())
    return [(m.start(), m.end()) for m in re.finditer(pattern, text)] if pattern else []


def _num(v: Any) -> float | None:
    try:
        return float(str(v).strip().rstrip("*"))
    except (TypeError, ValueError):
        return None


def same_value(a: Any, b: Any) -> bool:
    x, y = _num(a), _num(b)
    if x is not None and y is not None:
        return abs(x - y) < 1e-6
    return " ".join(str(a).split()).lower() == " ".join(str(b).split()).lower()


def _overlaps(a: Sequence[Span], b: Sequence[Span]) -> bool:
    return any(s1 < e2 and s2 < e1 for s1, e1 in a for s2, e2 in b)


def _distance(a: Sequence[Span], b: Sequence[Span]) -> int:
    return min((abs(s1 - s2) for s1, _ in a for s2, _ in b), default=0)


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z-]{2,}", text.lower())}


# --------------------------------------------------------------------------- expected items and claims


@dataclass
class Expected:
    item: AnswerKeyItem
    uid: str  # item id; ":sys" / ":dia" for the two halves of a blood pressure
    group: str  # lab / vital / diagnosis / medication / procedure
    concept: str | None
    value: Any
    spans: list[Span]
    page_type: str

    @property
    def must_review(self) -> bool:
        return self.item.expected_status is FindingStatus.NEEDS_REVIEW

    @property
    def context(self) -> Context:
        return (self.item.polarity, self.item.experiencer, self.item.certainty)


def expected_items(key: AnswerKeyDocument, loaded: LoadedDocument) -> list[Expected]:
    texts = {p.page_number: p.text for p in loaded.pages}
    out: list[Expected] = []
    for it in key.items:
        if it.edge_case in NOT_SCORED or it.page not in texts:
            continue
        text = texts[it.page]
        spans = quote_spans(text, it.quote)
        ptype = page_type(text)
        if it.kind in (FindingKind.LAB, FindingKind.VITAL):
            if it.code == BP_PANEL and isinstance(it.value, str) and "/" in it.value:
                sys_v, dia_v = it.value.split("/", 1)
                for part, bp_key, v in (("sys", "bp_systolic", sys_v), ("dia", "bp_diastolic", dia_v)):
                    out.append(Expected(it, f"{it.item_id}:{part}", "vital", bp_key, v, spans, ptype))
                continue
            concept = CODE_TO_CONCEPT.get(it.code or "")
            if concept is None:
                continue  # not a catalog concept: doc2fhir cannot auto-accept it
            group = _KIND_OF_CONCEPT[concept].value
            out.append(Expected(it, it.item_id, group, concept, it.value, spans, ptype))
        else:
            dx = CODE_TO_CONCEPT.get(it.code or "") if it.kind is FindingKind.DIAGNOSIS else None
            out.append(Expected(it, it.item_id, it.kind.value, dx, it.value, spans, ptype))
    return out


@dataclass
class Claim:
    """One extracted fact from any arm, in a common shape."""

    page: int
    group: str
    concept: str | None
    value: Any
    unit_ucum: str | None
    spans: list[Span]
    accepted: bool
    context: Context = (Polarity.AFFIRMED, Experiencer.PATIENT, Certainty.CERTAIN)
    label: str = ""
    status_attr: str | None = None
    finding_id: str | None = None


def claims_from_findings(findings: Iterable[Finding]) -> list[Claim]:
    out = []
    for f in findings:
        if not f.citations:
            continue
        page = f.citations[0].page
        concept = CODE_TO_CONCEPT.get(f.code.code) if f.code else None
        group = f.kind.value
        if concept in _KIND_OF_CONCEPT:
            group = _KIND_OF_CONCEPT[
                concept
            ].value  # lab vs vital follows the concept, not the channel's class
        out.append(
            Claim(
                page=page,
                group=group,
                concept=concept,
                value=f.value if f.value is not None else f.value_text,
                unit_ucum=f.unit_ucum,
                spans=[(c.char_start, c.char_end) for c in f.citations if c.page == page],
                accepted=f.status is FindingStatus.ACCEPTED,
                context=(f.polarity, f.experiencer, f.certainty),
                label=f.label or f.citations[0].quote,
                status_attr=f.attributes.get("status"),
                finding_id=f.finding_id,
            )
        )
    return out


def _context_attr(attrs: dict[str, str]) -> Context:
    def pick(enum: Any, key: str, default: Any) -> Any:
        try:
            return enum(attrs.get(key, default.value).lower())
        except ValueError:
            return default

    return (
        pick(Polarity, "polarity", Polarity.AFFIRMED),
        pick(Experiencer, "experiencer", Experiencer.PATIENT),
        pick(Certainty, "certainty", Certainty.CERTAIN),
    )


def claims_from_raws(page: int, raws: Iterable[RawExtraction]) -> list[Claim]:
    """The model's extractions taken as they are: every one counts as accepted, located where LangExtract
    aligned it (if it did), concept from the model's own name."""
    out = []
    for r in raws:
        kind = CLASS_TO_KIND.get(r.cls)
        if kind is None:
            continue
        spans: list[Span] = []  # matched without location (see module docstring)
        a = r.attributes
        if kind in (FindingKind.LAB, FindingKind.VITAL):
            name, value, unit = a.get("name"), a.get("value", ""), catalog.to_ucum(a.get("unit"))
            if catalog.is_blood_pressure(name, r.text) and "/" in value:
                sys_v, dia_v = value.split("/", 1)
                for concept, v in (("bp_systolic", sys_v), ("bp_diastolic", dia_v)):
                    out.append(Claim(page, "vital", concept, v, unit, spans, True, label=r.text))
                continue
            m = catalog.lookup_measurement(name, r.text)
            group = m.kind.value if m else kind.value
            out.append(Claim(page, group, m.key if m else None, value, unit, spans, True, label=r.text))
        elif kind is FindingKind.DIAGNOSIS:
            term = catalog.find_diagnosis_term(r.text)
            out.append(
                Claim(
                    page,
                    "diagnosis",
                    term.concept.key if term else None,
                    None,
                    None,
                    spans,
                    True,
                    context=_context_attr(a),
                    label=r.text,
                )
            )
        else:
            out.append(
                Claim(
                    page, kind.value, None, None, None, spans, True, label=r.text, status_attr=a.get("status")
                )
            )
    return out


# --------------------------------------------------------------------------- matching


@dataclass
class Outcome:
    claim: Claim
    kind: str  # tp | unsafe | fp | fp_context | duplicate | review_hit | review_ok | review_other
    expected: Expected | None = None


def _pick(cands: list[Expected], claim: Claim, taken: set[str]) -> tuple[Expected | None, bool]:
    """Nearest candidate not yet taken; else (nearest, True) to mark a duplicate."""
    if not cands:
        return None, False
    cands = sorted(cands, key=lambda e: _distance(claim.spans, e.spans) if claim.spans else 0)
    free = [e for e in cands if e.uid not in taken]
    return (free[0], False) if free else (cands[0], True)


def _located(claim: Claim, e: Expected) -> bool:
    return not claim.spans or _overlaps(claim.spans, e.spans)


def _name_match(e: Expected, claim: Claim) -> bool:
    item_words = _words(e.item.label) - {"infusion", "bolus", "line", "catheter"}
    return bool(item_words & _words(claim.label)) or not item_words


def match_page(expected: list[Expected], claims: list[Claim]) -> list[Outcome]:
    """Match the claims of one page to that page's answer-key items."""
    outcomes: list[Outcome] = []
    taken: set[str] = set()
    order = sorted(claims, key=lambda c: (not c.accepted, c.spans[0][0] if c.spans else 0))
    for c in order:
        target: Expected | None = None
        dup = False
        ctx_error = False
        if c.group in ("lab", "vital"):
            pool = [e for e in expected if e.group in ("lab", "vital") and e.concept == c.concept]
            strict = [e for e in pool if same_value(e.value, c.value) and _located(c, e)]
            target, dup = _pick(strict, c, taken)
            if target is None and c.spans:
                relaxed = [e for e in pool if e.must_review and _overlaps(c.spans, e.spans)]
                target, dup = _pick(relaxed, c, taken)
        elif c.group == "diagnosis":
            if c.concept is not None:
                same = [e for e in expected if e.group == "diagnosis" and e.concept == c.concept]
                ctx = [e for e in same if e.context == c.context]
                if ctx:
                    inside = [e for e in ctx if c.spans and _overlaps(c.spans, e.spans)]
                    target = inside[0] if inside else next((e for e in ctx if not e.must_review), ctx[0])
                    dup = target.uid in taken
                elif same:
                    target, ctx_error = same[0], True
            else:
                cands = [
                    e
                    for e in expected
                    if e.group == "diagnosis" and e.concept is None and _located(c, e) and _name_match(e, c)
                ]
                if cands:
                    target = cands[0]
                    dup = target.uid in taken
        else:
            cands = [e for e in expected if e.group == c.group and _located(c, e) and _name_match(e, c)]
            target, dup = _pick(cands, c, taken)

        if target is None:
            in_scope = c.concept is not None and c.group in CORE
            kind = ("fp" if in_scope else "out_of_scope") if c.accepted else "review_other"
            outcomes.append(Outcome(c, kind))
            continue
        if ctx_error:
            outcomes.append(Outcome(c, "fp_context" if c.accepted else "review_other", target))
            continue
        if dup:
            outcomes.append(Outcome(c, "duplicate", target))
            continue
        taken.add(target.uid)
        if c.accepted:
            kind = "unsafe" if target.must_review else "tp"
        else:
            kind = "review_ok" if target.must_review else "review_hit"
        outcomes.append(Outcome(c, kind, target))
    return outcomes


# --------------------------------------------------------------------------- metrics


@dataclass
class Counts:
    expected: int = 0  # key items that should be auto-accepted
    auto: int = 0  # ... accepted with the right value/context
    surfaced: int = 0  # ... found at all (accepted or kept for review)
    must_review: int = 0  # key items that must not be auto-accepted
    unsafe: int = 0  # accepted claims on items that must go to review
    tp: int = 0
    fp: int = 0  # accepted claims that match nothing (incl. wrong context)
    review: int = 0  # claims kept for review (review burden)
    duplicates: int = 0
    out_of_scope: int = 0  # accepted claims outside what the key covers (not judged)

    @property
    def precision(self) -> float | None:
        n = self.tp + self.fp + self.unsafe
        return self.tp / n if n else None

    @property
    def recall(self) -> float | None:
        return self.auto / self.expected if self.expected else None

    @property
    def found(self) -> float | None:
        return self.surfaced / self.expected if self.expected else None

    @property
    def f1(self) -> float | None:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if p and r else None

    def to_dict(self) -> dict[str, Any]:
        return {
            **{k: getattr(self, k) for k in self.__dataclass_fields__},
            "precision": self.precision,
            "recall": self.recall,
            "found": self.found,
            "f1": self.f1,
        }


def _item_outcome(e: Expected, hits: list[Outcome]) -> str:
    kinds = {o.kind for o in hits}
    if e.must_review:
        return "unsafe" if "unsafe" in kinds else ("flagged" if "review_ok" in kinds else "not_extracted")
    return "accepted" if "tp" in kinds else ("review" if "review_hit" in kinds else "missed")


@dataclass
class ArmScore:
    overall: Counts = field(default_factory=Counts)
    core: Counts = field(default_factory=Counts)  # labs, vitals, diagnoses: the headline numbers
    by_group: dict[str, Counts] = field(default_factory=dict)
    by_page_type: dict[str, Counts] = field(default_factory=dict)
    items: dict[str, str] = field(default_factory=dict)  # uid -> accepted/review/missed/unsafe/flagged/...
    edge_cases: dict[str, dict[str, Any]] = field(default_factory=dict)
    unit_errors: int = 0
    context: dict[str, int] = field(default_factory=lambda: {"right": 0, "wrong": 0})
    fp_examples: list[dict[str, Any]] = field(default_factory=list)
    fhir: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "overall": self.overall.to_dict(),
            "core": self.core.to_dict(),
            "by_group": {k: v.to_dict() for k, v in self.by_group.items()},
            "by_page_type": {k: v.to_dict() for k, v in self.by_page_type.items()},
            "items": self.items,
            "edge_cases": self.edge_cases,
            "unit_errors": self.unit_errors,
            "context": self.context,
            "fp_examples": self.fp_examples,
            "fhir": self.fhir,
        }


def score_claims(
    expected: list[Expected], claims: list[Claim], loaded: LoadedDocument, pages: set[int] | None = None
) -> tuple[ArmScore, list[Outcome]]:
    texts = {p.page_number: p.text for p in loaded.pages}
    exp = [e for e in expected if pages is None or e.item.page in pages]
    cl = [c for c in claims if pages is None or c.page in pages]
    outcomes: list[Outcome] = []
    for n in sorted({e.item.page for e in exp} | {c.page for c in cl}):
        outcomes += match_page([e for e in exp if e.item.page == n], [c for c in cl if c.page == n])

    s = ArmScore()

    def buckets(group: str, ptype: str) -> list[Counts]:
        core = [s.core, s.by_page_type.setdefault(ptype, Counts())] if group in CORE else []
        return [s.overall, s.by_group.setdefault(group, Counts()), *core]

    hits: dict[str, list[Outcome]] = {}
    for o in outcomes:
        if o.expected is not None:
            hits.setdefault(o.expected.uid, []).append(o)
    for e in exp:
        out = _item_outcome(e, hits.get(e.uid, []))
        s.items[e.uid] = out
        for b in buckets(e.group, e.page_type):
            if e.must_review:
                b.must_review += 1
            else:
                b.expected += 1
                b.auto += out == "accepted"
                b.surfaced += out in ("accepted", "review")
        if e.item.edge_case is not None:
            correct = out in ("flagged", "not_extracted") if e.must_review else out == "accepted"
            unit_ok = True
            if e.item.edge_case is EdgeCaseTag.UNIT_F_VS_C and out == "accepted":
                want = catalog.to_ucum(e.item.unit)
                unit_ok = all(o.claim.unit_ucum == want for o in hits.get(e.uid, []) if o.kind == "tp")
            s.edge_cases[e.uid] = {
                "edge_case": e.item.edge_case.value,
                "quote": e.item.quote if len(e.item.quote) < 60 else e.item.quote[:57] + "...",
                "page": e.item.page,
                "expected": e.item.expected_status.value,
                "outcome": out,
                "correct": correct and unit_ok,
            }

    for o in outcomes:
        c = o.claim
        ptype = o.expected.page_type if o.expected else page_type(texts.get(c.page, ""))
        group = o.expected.group if o.expected else c.group
        for b in buckets(group, ptype):
            b.tp += o.kind == "tp"
            b.fp += o.kind in ("fp", "fp_context")
            b.unsafe += o.kind == "unsafe"
            b.review += o.kind in ("review_hit", "review_ok", "review_other")
            b.duplicates += o.kind == "duplicate"
            b.out_of_scope += o.kind == "out_of_scope"
        if o.kind == "tp" and o.expected and o.expected.item.unit and c.unit_ucum:
            want = catalog.to_ucum(o.expected.item.unit)
            s.unit_errors += want is not None and want != c.unit_ucum
        if c.group == "diagnosis" and o.expected is not None and c.concept is not None:
            # matched with a concept: review_other here means right concept, wrong context
            s.context["wrong" if o.kind in ("fp_context", "review_other") else "right"] += 1
        if o.kind in ("fp", "fp_context", "unsafe") and len(s.fp_examples) < 40:
            s.fp_examples.append(
                {
                    "page": c.page,
                    "outcome": o.kind,
                    "group": group,
                    "label": c.label[:80],
                    "value": c.value,
                    "concept": c.concept,
                    "key_quote": o.expected.item.quote[:80] if o.expected else None,
                }
            )
    return s, outcomes


def fhir_summary(
    doc: FindingsDocument, outcomes: list[Outcome], pages: set[int] | None = None
) -> dict[str, Any]:
    """What the shipped converter makes of an arm's findings, and how many key facts end up in FHIR."""
    if pages is not None:
        doc = doc.model_copy(update={"findings": [f for f in doc.findings if f.citations[0].page in pages]})
    mapping = map_findings(doc)
    resources = [e.resource for e in mapping.entries]
    types = Counter(r["resourceType"] for r in resources)
    clinical = [r for r in resources if r["resourceType"] in ("Observation", "Condition")]
    cited = sum(
        1 for r in clinical if any("evidence-citation" in x.get("url", "") for x in r.get("extension", []))
    )
    mapped = {e.finding_id for e in mapping.entries if e.finding_id}
    facts: set[str] = set()
    wrong: set[str] = set()
    for o in outcomes:
        fid = o.claim.finding_id
        if fid in mapped and o.expected is not None and o.kind == "tp":
            facts.add(o.expected.uid)
        elif fid in mapped and o.kind in ("fp", "fp_context", "unsafe"):
            wrong.add(fid or "")
    return {
        "resources": dict(types),
        "clinical_resources": len(clinical),
        "with_citation": cited,
        "key_facts_in_fhir": len(facts),
        "wrong_resources": len(wrong),
        "skipped": len(mapping.skipped),
    }


# --------------------------------------------------------------------------- runs


class _Replay:
    """A PageExtractor that returns a run's recorded extractions (raises for pages it has no record of)."""

    def __init__(self, run: Run, loaded: LoadedDocument) -> None:
        self.by_text = {p.text: run.pages.get(p.page_number) for p in loaded.pages}

    def __call__(self, page_text: str) -> list[RawExtraction]:
        rec = self.by_text.get(page_text)
        if rec is None:
            raise LookupError("page not recorded in this run")
        if rec.failed:
            raise RuntimeError(f"recorded failure: {rec.failed}")
        return rec.raw_extractions()


def speed(run: Run, pages: set[int] | None = None) -> dict[str, Any]:
    recs = [r for r in run.pages.values() if pages is None or r.page in pages]
    ok = [r for r in recs if not r.failed]
    calls = [c for r in recs for c in r.calls]
    secs = [r.seconds for r in ok]
    out_tokens = [c.get("output_tokens") for c in calls]
    gen_seconds = sum(c["seconds"] for c in calls if c.get("output_tokens"))
    sessions = run.meta.get("sessions", [])
    return {
        "pages_recorded": len(recs),
        "pages_failed": len(recs) - len(ok),
        "seconds_total": round(sum(r.seconds for r in recs), 1),
        "seconds_per_page_median": round(median(secs), 2) if secs else None,
        "calls": len(calls),
        "calls_not_parsed": sum(1 for c in calls if not c["parsed"]),
        "calls_cut_at_cap": sum(1 for c in calls if c.get("stop_reason") == "length"),
        "output_tokens": sum(t for t in out_tokens if t) or None,
        "tokens_per_second": round(sum(t for t in out_tokens if t) / gen_seconds, 1) if gen_seconds else None,
        "workers": max((s.get("workers", 1) for s in sessions), default=1),
        "backend": "; ".join(sorted({s.get("backend") or "" for s in sessions} - {""})),
    }


def safety(run: Run, loaded: LoadedDocument, pages: set[int] | None = None) -> dict[str, Any]:
    """Model output our grounding blocked: quotes not on the page, values not in the quote."""
    blocked: Counter[str] = Counter()
    raws = 0
    for p in loaded.pages:
        if pages is not None and p.page_number not in pages:
            continue
        rec = run.pages.get(p.page_number)
        if rec is None or rec.failed:
            continue
        r = rec.raw_extractions()
        raws += len(r)
        _, issues = ground_raw_extractions(document_id=loaded.source.document_id, page=p, raws=r)
        blocked.update(_REJECTED[i.code] for i in issues if i.code in _REJECTED)
    return {"raw_extractions": raws, **dict(blocked), "blocked": sum(blocked.values())}


@dataclass
class Score:
    pdf: str
    document_id: str
    pages: list[int]
    key_items: int
    rules: ArmScore
    runs: dict[str, dict[str, Any]]  # run name -> {"meta", "speed", "safety", "arms": {arm: ArmScore}}

    def to_dict(self) -> dict[str, Any]:
        return {
            "pdf": self.pdf,
            "document_id": self.document_id,
            "pages": self.pages,
            "key_items": self.key_items,
            "rules": self.rules.to_dict(),
            "runs": {
                name: {
                    "meta": r["meta"],
                    "speed": r["speed"],
                    "safety": r["safety"],
                    "arms": {a: s.to_dict() for a, s in r["arms"].items()},
                }
                for name, r in self.runs.items()
            },
        }


def score(
    pdf: Path,
    key: AnswerKeyDocument,
    runs: Sequence[Run],
    *,
    pages: Sequence[int] | None = None,
) -> Score:
    loaded = load_pdf(pdf)
    if key.metadata.document_id != loaded.source.document_id:
        raise SystemExit(f"answer key is for another PDF ({key.metadata.filename}); regenerate the pair")
    page_set = set(pages) if pages else None
    expected = expected_items(key, loaded)

    rules_doc = extract_document(pdf)
    rules_score, rules_out = score_claims(
        expected, claims_from_findings(rules_doc.findings), loaded, page_set
    )
    rules_score.fhir = fhir_summary(rules_doc, rules_out, page_set)

    results: dict[str, dict[str, Any]] = {}
    for run in runs:
        if run.meta.get("document_id") != loaded.source.document_id:
            continue
        unguarded: list[Claim] = []
        grounded: list[Finding] = []
        for p in loaded.pages:
            rec = run.pages.get(p.page_number)
            if rec is None or rec.failed:
                continue
            raws = rec.raw_extractions()
            unguarded += claims_from_raws(p.page_number, raws)
            grounded += ground_raw_extractions(document_id=loaded.source.document_id, page=p, raws=raws)[0]
        hybrid_doc = extract_document(
            pdf, llm=_Replay(run, loaded), llm_config=LLMConfig(model=run.model, unload_after=False)
        )
        arms: dict[str, ArmScore] = {}
        arms["llm_unguarded"], _ = score_claims(expected, unguarded, loaded, page_set)
        arms["llm_grounded"], _ = score_claims(expected, claims_from_findings(grounded), loaded, page_set)
        arms["hybrid"], h_out = score_claims(
            expected, claims_from_findings(hybrid_doc.findings), loaded, page_set
        )
        arms["hybrid"].fhir = fhir_summary(hybrid_doc, h_out, page_set)
        results[run.name] = {
            "meta": run.meta,
            "speed": speed(run, page_set),
            "safety": safety(run, loaded, page_set),
            "arms": arms,
        }

    return Score(
        pdf=pdf.name,
        document_id=loaded.source.document_id,
        pages=sorted(page_set) if page_set else [p.page_number for p in loaded.pages],
        key_items=sum(1 for item in key.items if page_set is None or item.page in page_set),
        rules=rules_score,
        runs=results,
    )
