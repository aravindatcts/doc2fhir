"""Benchmark: answer-key coverage, matching, recording (fake model), scoring arms and the report."""

from __future__ import annotations

import importlib.util
import io
import json
import sys
import urllib.request
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from doc2fhir_bench import report
from doc2fhir_bench.runs import PageRecord, find_runs, load_run, page_file, record
from doc2fhir_bench.score import Claim, Expected, match_page, score
from doc2fhir_contracts import (
    AnswerKeyDocument,
    AnswerKeyItem,
    Certainty,
    Experiencer,
    FindingKind,
    FindingStatus,
    Polarity,
)
from doc2fhir_extract import llm as llm_mod
from doc2fhir_extract.llm import CallStat, LLMConfig, RawExtraction

ROOT = Path(__file__).resolve().parents[1]


def _make_chart() -> ModuleType:
    scripts = str(ROOT / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    spec = importlib.util.spec_from_file_location("make_chart", ROOT / "scripts" / "make_chart.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def chart(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, AnswerKeyDocument]:
    out = tmp_path_factory.mktemp("bench") / "chart_5day.pdf"
    pdf, _, key = _make_chart().generate_chart(out, days=5, seed=42)
    return pdf, key


# --------------------------------------------------------------------------- answer key


def test_answer_key_covers_everything_the_rules_channel_accepts(
    chart: tuple[Path, AnswerKeyDocument],
) -> None:
    """Coverage guard: an accepted rules finding that matches no answer-key item means a line is unkeyed."""
    pdf, key = chart
    result = score(pdf, key, [])
    assert result.rules.core.fp == 0, result.rules.fp_examples
    assert result.rules.core.tp > 200
    # Flowsheet cells and MAR rows are keyed: the key is not limited to what the rules can read.
    assert result.rules.by_page_type["flowsheet"].expected > 300
    assert result.rules.by_group["medication"].expected > 30


def test_answer_key_historical_diagnosis_is_held(chart: tuple[Path, AnswerKeyDocument]) -> None:
    pdf, key = chart
    result = score(pdf, key, []).rules
    history = next(e for e in result.edge_cases.values() if e["quote"] == "Pneumonia in 2019")
    assert history["outcome"] == "flagged"
    assert result.core.unsafe == 0
    assert result.fhir and result.fhir["wrong_resources"] == 0


def test_selected_pages_scope_reference_items_and_mapped_resources(
    chart: tuple[Path, AnswerKeyDocument],
) -> None:
    pdf, key = chart
    result = score(pdf, key, [], pages=[14])
    assert result.key_items == sum(item.page == 14 for item in key.items)
    assert result.rules.fhir is not None
    assert result.rules.fhir["clinical_resources"] > 0
    assert "MedicationAdministration" not in result.rules.fhir["resources"]


# --------------------------------------------------------------------------- matching


def _item(**kw: Any) -> AnswerKeyItem:
    base: dict[str, Any] = {"item_id": "ak-1", "kind": FindingKind.LAB, "label": "x", "page": 1, "quote": "q"}
    return AnswerKeyItem(**{**base, **kw})


def _exp(uid: str, concept: str, value: Any, span: tuple[int, int], **kw: Any) -> Expected:
    group = kw.pop("group", "lab")
    return Expected(_item(item_id=uid, **kw), uid, group, concept, value, [span], "narrative")


def _claim(concept: str | None, value: Any, span: tuple[int, int], accepted: bool = True, **kw: Any) -> Claim:
    group = kw.pop("group", "lab")
    return Claim(1, group, concept, value, None, [span], accepted, **kw)


def test_match_one_claim_per_item_value_and_place() -> None:
    exp = [_exp("a", "lactate", 4.6, (0, 18)), _exp("b", "lactate", 4.6, (100, 118))]
    claims = [
        _claim("lactate", "4.6", (0, 18)),  # tp (a)
        _claim("lactate", "4.6", (2, 10)),  # same place again: duplicate
        _claim("lactate", "4.6", (100, 118), accepted=False),  # kept for review: surfaced (b)
        _claim("lactate", "9.9", (100, 118)),  # value not in the key: fp
        _claim("creatinine", "4.6", (0, 18)),  # wrong concept: fp
    ]
    kinds = [o.kind for o in match_page(exp, claims)]
    assert sorted(kinds) == sorted(["tp", "duplicate", "review_hit", "fp", "fp"])


def test_accepting_a_value_that_must_be_reviewed_is_unsafe_whatever_its_value() -> None:
    exp = [_exp("t", "mean_arterial_pressure", "68-74", (10, 19), expected_status=FindingStatus.NEEDS_REVIEW)]
    (o,) = match_page(exp, [_claim("mean_arterial_pressure", "68", (10, 16))])
    assert o.kind == "unsafe"
    (o,) = match_page(exp, [_claim("mean_arterial_pressure", "68", (10, 16), accepted=False)])
    assert o.kind == "review_ok"


def test_diagnosis_facts_count_once_and_need_the_right_context() -> None:
    dx = {"group": "diagnosis", "kind": FindingKind.DIAGNOSIS}
    exp = [_exp("d", "pneumonia", None, (0, 9), **dx)]
    neg = (Polarity.NEGATED, Experiencer.PATIENT, Certainty.CERTAIN)
    outcomes = match_page(
        exp,
        [
            _claim("pneumonia", None, (0, 9), group="diagnosis"),
            _claim("pneumonia", None, (50, 59), group="diagnosis"),  # second mention of the same fact
            _claim("pneumonia", None, (80, 89), group="diagnosis", context=neg),  # wrong context
        ],
    )
    assert [o.kind for o in outcomes] == ["tp", "duplicate", "fp_context"]


# --------------------------------------------------------------------------- recording and scoring


class FakeRunner:
    """Returns a real lab line from the page, a made-up one, and fails on one page."""

    def __init__(self, fail_page_text: str | None = None) -> None:
        self.calls: list[CallStat] = []
        self.fail_page_text = fail_page_text

    def __call__(self, page_text: str) -> list[RawExtraction]:
        self.calls.append(CallStat(0.1, 10, True, {"lab": 2}, output="{}", output_tokens=5))
        if page_text == self.fail_page_text:
            raise TimeoutError("model timed out")
        raws = []
        real = "Lactate 4.6 mmol/L"
        if real in page_text:
            s = page_text.index(real)
            raws.append(
                RawExtraction(
                    "lab",
                    real,
                    {"name": "Lactate", "value": "4.6", "unit": "mmol/L"},
                    "match_exact",
                    s,
                    s + 18,
                )
            )
            # made up, not on the page; LangExtract still attaches it near the real one (as in spike S0)
            raws.append(
                RawExtraction(
                    "lab",
                    "Lactate 9.9 mmol/L",
                    {"name": "Lactate", "value": "9.9", "unit": "mmol/L"},
                    "match_fuzzy",
                    s,
                    s + 18,
                )
            )
        return raws


def test_record_is_resumable_and_scoring_shows_what_grounding_blocks(
    chart: tuple[Path, AnswerKeyDocument], tmp_path: Path
) -> None:
    pdf, key = chart
    cfg = LLMConfig(model="fake:1b", unload_after=False)
    pages = [4, 5, 9]
    from doc2fhir_extract.pdf import load_pdf

    fail_text = load_pdf(pdf).pages[8].text  # page 9
    messages: list[str] = []
    out = record(
        pdf,
        cfg,
        root=tmp_path,
        pages=pages,
        make_runner=lambda c: FakeRunner(fail_text),
        check_server=False,
        say=messages.append,
    )
    assert PageRecord.load(page_file(out, 9)).failed == "TimeoutError: model timed out"
    assert (
        PageRecord.load(page_file(out, 4)).raws
        and PageRecord.load(page_file(out, 4)).calls[0]["output"] == "{}"
    )

    # resume: nothing left to do; --retry-failed re-records the failed page only
    calls: list[int] = []

    def counting(c: LLMConfig) -> FakeRunner:
        r = FakeRunner()
        calls.append(1)
        return r

    record(pdf, cfg, root=tmp_path, pages=pages, make_runner=counting, check_server=False)
    assert calls == []
    record(pdf, cfg, root=tmp_path, pages=pages, make_runner=counting, check_server=False, retry_failed=True)
    assert calls == [1] and PageRecord.load(page_file(out, 9)).failed is None
    assert len(json.loads((out / "meta.json").read_text())["sessions"]) == 3

    (run,) = find_runs(tmp_path, pdf)
    result = score(pdf, key, [run], pages=pages)
    assert score(pdf, key, [run], pages=pages).to_dict() == result.to_dict()
    arms = result.runs["fake:1b"]["arms"]
    assert arms["llm_unguarded"].core.fp >= 2  # the made-up 9.9 values, accepted as is
    assert arms["llm_grounded"].core.fp == 0  # ... blocked by grounding
    assert result.runs["fake:1b"]["safety"]["blocked"] >= 2
    assert arms["hybrid"].core.tp >= result.rules.core.tp
    assert (
        arms["hybrid"].fhir
        and arms["hybrid"].fhir["with_citation"] == arms["hybrid"].fhir["clinical_resources"]
    )
    assert load_run(out).pages.keys() == {4, 5, 9}

    subset = score(pdf, key, [run], pages=[9]).runs["fake:1b"]
    assert subset["speed"]["pages_recorded"] == 1
    assert subset["safety"]["raw_extractions"] == len(run.pages[9].raws)

    md = report.render(result.to_dict())
    assert "## Results for fake:1b" in md and "## Safety: what the grounding blocks" in md


# --------------------------------------------------------------------------- OpenAI-compatible provider


def test_openai_chat_sends_the_same_prompt_json_constrained(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: dict[str, Any] = {}

    class Resp(io.BytesIO):
        def __enter__(self) -> Resp:
            return self

        def __exit__(self, *a: object) -> None:
            pass

    def fake_urlopen(req: Any, timeout: int) -> Resp:
        sent["url"], sent["body"] = req.full_url, json.loads(req.data)
        reply = {
            "choices": [{"message": {"content": '{"extractions": []}'}, "finish_reason": "length"}],
            "usage": {"prompt_tokens": 900, "completion_tokens": 6000},
        }
        return Resp(json.dumps(reply).encode())

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    payload = {
        "model": "m",
        "prompt": "P",
        "format": "json",
        "options": {"temperature": 0.0, "num_predict": 6000},
    }
    out = llm_mod._openai_chat("http://h:8000/v1", payload, 30)
    assert sent["url"] == "http://h:8000/v1/chat/completions"
    assert sent["body"]["messages"] == [{"role": "user", "content": "P"}]
    assert sent["body"]["max_tokens"] == 6000 and sent["body"]["response_format"] == {"type": "json_object"}
    assert out == {"response": '{"extractions": []}', "done_reason": "length", "prompt_eval_count": 900,
                   "eval_count": 6000}  # fmt: skip
