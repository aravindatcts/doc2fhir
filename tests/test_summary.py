"""Clinical-course summary: prompt from timeline events only, sentence checks, endpoints. The model is a stub;
no model is called. Synthetic data only."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import httpx
import pytest
from doc2fhir_api.app import create_app
from doc2fhir_api.summary import (
    build_prompt,
    check_sentence,
    ollama_llm,
    openai_llm,
    select_events,
    summarize,
)
from doc2fhir_api.timeline import ServerSnapshot, TimelineResponse, build_timeline
from doc2fhir_cli.cli import RunResult
from fastapi.testclient import TestClient

from tests.test_timeline import _bundle, _dx, _ma, _obs, _wait


def _timeline() -> TimelineResponse:
    return build_timeline(
        "r1",
        _bundle(
            _obs("lac1", "2524-7", "Lactate", 4.6, "mmol/L", "2026-11-09T05:55"),
            _obs(
                "lac1b", "2524-7", "Lactate", 4.6, "mmol/L", "2026-11-09T05:55"
            ),  # restated: one prompt line
            _obs("lac2", "2524-7", "Lactate", 1.4, "mmol/L", "2026-11-10T17:00"),
            _ma("ne1", "2026-11-09T06:30", "in-progress", rate=(0.05, "ug/kg/min")),
            _dx("sx", "Septic shock", "2026-11-09T08:00"),
        ),
        ServerSnapshot(status="disabled"),
    )


def _ids(prompt: str) -> dict[str, str]:
    """label -> short id of its first line (what a model would read)."""
    out: dict[str, str] = {}
    for line in prompt.splitlines():
        m = re.match(r"(E\d+) \| [^|]+ \| [^|]+ \| ([^|]+?) \|? ?([^|]*)", line)
        if m:
            out.setdefault(f"{m[2].strip()} {m[3].strip()}".strip(), m[1])
    return out


def test_prompt_lists_timeline_events_once_each_with_short_ids() -> None:
    prompt, pe = build_prompt(_timeline())
    assert len(pe.ids) == 4  # the restated lactate is one line
    assert "E1 | 2026-11-09 05:55 | lab | Lactate | 4.6 mmol/L" in prompt
    assert "Norepinephrine | 0.05 ug/kg/min | in-progress" in prompt
    assert pe.ids["E1"] == "Observation/lac1"


def test_sentence_checks_numbers_times_dates_and_concepts() -> None:
    t = _timeline()
    ev = {e.id: e for d in t.days for e in d.events}
    lac1, lac2, ne, sx = (
        ev["Observation/lac1"],
        ev["Observation/lac2"],
        ev["MedicationAdministration/ne1"],
        ev["Condition/sx"],
    )
    assert (
        check_sentence("Lactate was 4.6 mmol/L at 05:55 on 11/09 and 1.4 mmol/L on 11/10.", [lac1, lac2])
        == []
    )
    assert check_sentence("Lactate peaked at 5.8 mmol/L.", [lac1]) == ["number_not_in_cited_events:5.8"]
    assert check_sentence("Lactate was 4.6 at 07:00.", [lac1]) == ["time_not_in_cited_events:07:00"]
    assert check_sentence("Lactate was 4.6 on 11/12.", [lac1]) == ["date_not_in_cited_events:11/12"]
    assert check_sentence("Norepinephrine was started for septic shock.", [lac1]) == [
        "concept_not_in_cited_events:Norepinephrine",
        "concept_not_in_cited_events:septic shock",
    ]
    assert check_sentence("Norepinephrine was started at 06:30 for septic shock.", [ne, sx]) == [
        "unsupported_relationship"
    ]
    # a derived number (a duration) is not in any event: rejected, even if arithmetically right
    assert check_sentence("Lactate fell over 36 hours.", [lac1, lac2]) == ["number_not_in_cited_events:36"]
    # "map" as an English word is not the MAP test
    assert check_sentence("The plan was to map the course of lactate.", [lac1]) == []
    assert check_sentence("Something happened.", []) == ["no_cited_events"]


def test_summary_binds_values_and_times_to_the_same_events() -> None:
    lac1, lac2 = [
        e for day in _timeline().days for e in day.events if e.id in {"Observation/lac1", "Observation/lac2"}
    ]
    assert check_sentence("Lactate rose from 4.6 to 1.4 mmol/L.", [lac1, lac2])
    assert check_sentence("Lactate fell from 1.4 to 4.6 mmol/L.", [lac1, lac2])
    assert check_sentence("Lactate went from 1.4 to 4.6 mmol/L.", [lac1, lac2])
    assert check_sentence("Lactate was 1.4 mmol/L at 05:55 on 11/09.", [lac1, lac2])
    assert check_sentence("Lactate was 4.6 mmol/L on 2025-11-09.", [lac1, lac2])
    assert check_sentence("Lactate was 4.6 mg/dL on 11/09/2026.", [lac1, lac2])
    assert check_sentence("Lactate fell from 4.6 to 1.4 mmol/L.", [lac2, lac1]) == []


def test_summary_checks_value_against_named_concept() -> None:
    selected = [
        e
        for day in _timeline().days
        for e in day.events
        if e.id in {"Observation/lac1", "MedicationAdministration/ne1"}
    ]
    assert check_sentence("Lactate was 0.05 mmol/L.", selected)


def _stub(sentences: list[dict[str, Any]]) -> Any:
    seen: list[str] = []

    def llm(prompt: str) -> str:
        seen.append(prompt)
        return json.dumps({"sentences": sentences})

    llm.seen = seen  # type: ignore[attr-defined]
    return llm


def test_only_checked_sentences_are_accepted_and_rejections_keep_reasons() -> None:
    llm = _stub(
        [
            {"text": "Lactate was 4.6 mmol/L at 05:55 on 11/09.", "events": ["E1"]},
            {"text": "Norepinephrine was started at 06:30 at 0.05 ug/kg/min.", "events": ["E2"]},
            {"text": "Lactate normalised to 0.9 mmol/L.", "events": ["E4"]},
            {"text": "Blood cultures grew Streptococcus.", "events": ["E99"]},
        ]
    )
    out = summarize(_timeline(), llm, model="stub")
    assert (out.status, out.accepted, out.rejected, out.events_in_prompt) == ("ok", 2, 2, 4)
    assert out.sentences[0].event_ids == ["Observation/lac1"]
    assert out.sentences[2].reasons == ["number_not_in_cited_events:0.9"]
    assert out.sentences[3].reasons == ["unknown_event:E99", "no_cited_events"]
    assert "PDF" not in llm.seen[0] or "never" in llm.seen[0]  # only timeline events are sent


def test_model_failures_are_reported_not_raised() -> None:
    def broken(_: str) -> str:
        raise TimeoutError("model took too long")

    assert summarize(_timeline(), broken).status == "model_error"
    assert summarize(_timeline(), lambda _: "not json").status == "model_output_not_parsed"
    none_ok = summarize(_timeline(), _stub([{"text": "Lactate was 9.9.", "events": ["E1"]}]))
    assert none_ok.status == "no_grounded_sentences" and none_ok.accepted == 0
    empty = build_timeline("r0", _bundle(), ServerSnapshot(status="disabled"))
    assert summarize(empty, broken).status == "no_events"


def test_over_the_cap_keeps_every_non_measurement_and_the_extremes() -> None:
    t = build_timeline(
        "r1",
        _bundle(
            *[
                _obs(
                    f"o{i}",
                    "2524-7",
                    "Lactate",
                    float(i),
                    "mmol/L",
                    f"2026-11-{9 + i // 10:02d}T{i % 10:02d}:00",
                )
                for i in range(1, 30)
            ],
            _ma("ne1", "2026-11-09T06:30", "in-progress", rate=(0.05, "ug/kg/min")),
        ),
        ServerSnapshot(status="disabled"),
    )
    kept = select_events(t, max_events=6)
    values = sorted(e.value for e in kept if e.resource_type == "Observation")  # type: ignore[type-var]
    assert "MedicationAdministration/ne1" in {e.id for e in kept}
    assert values[0] == 1.0 and values[-1] == 29.0


def test_summary_endpoints(tmp_path: Path) -> None:
    def runner(pdf_path: Path, out_dir: Path) -> RunResult:
        b, f = out_dir / "x.bundle.json", out_dir / "x.findings.json"
        b.write_text(
            json.dumps(_bundle(_obs("lac1", "2524-7", "Lactate", 4.6, "mmol/L", "2026-11-09T05:55")))
        )
        f.write_text(json.dumps({"findings": []}))
        return RunResult(findings_path=f, bundle_path=b)

    llm = _stub([{"text": "Lactate was 4.6 mmol/L.", "events": ["E1"]}])
    client = TestClient(
        create_app(sessions_dir=tmp_path, runner=runner, summary_llm=llm, summary_model="stub")
    )
    rid = client.post("/api/runs", files={"file": ("a.pdf", b"%PDF-1.4", "application/pdf")}).json()["run_id"]
    assert client.post(f"/api/runs/{rid}/summary").status_code == 409  # not run yet
    client.post(f"/api/runs/{rid}/start")
    _wait(client, rid)
    assert client.get(f"/api/runs/{rid}/summary").status_code == 404
    made = client.post(f"/api/runs/{rid}/summary").json()
    assert (made["status"], made["accepted"], made["model"]) == ("ok", 1, "stub")
    assert client.get(f"/api/runs/{rid}/summary").json()["sentences"] == made["sentences"]
    path = tmp_path / rid / "clinical-summary.json"
    path.write_text(
        json.dumps(made), encoding="utf-8"
    )  # older cache format, before event-relationship checks
    assert client.get(f"/api/runs/{rid}/summary").status_code == 404
    assert client.post("/api/runs/nope/summary").status_code == 404


def test_json_with_text_around_it_is_read() -> None:
    raw = (
        'Here is the summary:\n{"sentences": [{"text": "Lactate was 4.6 mmol/L.", "events": ["E1"]}]}\nDone.'
    )
    out = summarize(_timeline(), lambda _: raw)
    assert (out.status, out.accepted) == ("ok", 1)
    assert summarize(_timeline(), lambda _: "").error == "the model returned an empty answer"


def test_ollama_adapter_turns_thinking_off_and_reports_an_empty_answer() -> None:
    """MedGemma 2 thinks by default; its reasoning can use the whole output budget and leave no answer."""
    sent: list[dict[str, Any]] = []
    reply: dict[str, Any] = {"response": '{"sentences": []}'}

    def handler(req: httpx.Request) -> httpx.Response:
        sent.append(json.loads(req.content))
        return httpx.Response(200, json=reply)

    llm = ollama_llm("medgemma2:e4b", transport=httpx.MockTransport(handler))
    assert llm("p") == '{"sentences": []}'
    assert sent[0]["think"] is False and sent[0]["format"] == "json"

    reply.clear()
    reply.update({"response": "", "thinking": "x" * 9000, "done_reason": "length", "eval_count": 4096})
    out = summarize(_timeline(), llm)
    assert out.status == "model_error"
    assert "empty answer (done_reason=length, 4096 tokens generated, 9000 characters of thinking)" in (
        out.error or ""
    )

    with pytest.raises(ValueError, match="Unsupported LLM URL"):
        ollama_llm("medgemma2:e4b", "file:///etc/passwd")


def test_short_alias_substring_inside_word_does_not_pass_concept_check() -> None:
    t = build_timeline(
        "r1",
        _bundle(
            _obs(
                "lac1",
                "2524-7",
                "Lactate (taking three draws)",
                4.6,
                "mmol/L",
                "2026-11-09T05:55",
            )
        ),
        ServerSnapshot(status="disabled"),
    )
    (lac,) = [e for d in t.days for e in d.events]
    # "taking" contains "aki" and "three" contains "hr", neither is a cited concept.
    assert check_sentence("Patient developed AKI and elevated HR.", [lac]) == [
        "concept_not_in_cited_events:AKI",
        "concept_not_in_cited_events:HR",
    ]


def test_blood_pressure_not_treated_as_date_and_iso_date_checked() -> None:
    t = build_timeline(
        "r1",
        _bundle(
            _obs("sys1", "8480-6", "BP (systolic)", 84.0, "mm[Hg]", "2026-11-09T05:55"),
            _obs("dia1", "8462-4", "BP (diastolic)", 50.0, "mm[Hg]", "2026-11-09T05:55"),
            _obs("lac1", "2524-7", "Lactate", 4.6, "mmol/L", "2026-11-09T05:55"),
        ),
        ServerSnapshot(status="disabled"),
    )
    ev = {e.id: e for d in t.days for e in d.events}
    sys1, dia1, lac1 = ev["Observation/sys1"], ev["Observation/dia1"], ev["Observation/lac1"]
    assert check_sentence("BP was 84/50 on 2026-11-09.", [sys1, dia1]) == []
    # Swapped ISO date (09/11 instead of 11/09) is rejected even though 9 and 11 are in the timestamp.
    assert check_sentence("Lactate was 4.6 on 2026-09-11.", [lac1]) == ["date_not_in_cited_events:2026-09-11"]
    # Mentioning BP when only citing lactate is caught.
    assert check_sentence("BP was 4.6.", [lac1]) == ["concept_not_in_cited_events:BP"]


def test_non_list_events_and_too_many_cited_events() -> None:
    # Non-list events (int or single string) must not crash summarize().
    out = summarize(
        _timeline(),
        _stub(
            [
                {"text": "Lactate was 4.6 mmol/L.", "events": 1},
                {"text": "Lactate was 4.6 mmol/L.", "events": "E1"},
            ]
        ),
    )
    assert out.sentences[0].accepted is False and out.sentences[0].reasons == ["no_cited_events"]
    assert out.sentences[1].accepted is True

    # Citing more than MAX_CITED (12) events is rejected with too_many_cited_events.
    t = build_timeline(
        "r1",
        _bundle(
            *[
                _obs(f"o{i}", "2524-7", "Lactate", float(i), "mmol/L", f"2026-11-09T{i:02d}:00")
                for i in range(1, 15)
            ]
        ),
        ServerSnapshot(status="disabled"),
    )
    out13 = summarize(
        t,
        _stub([{"text": "Lactate was 1 mmol/L.", "events": [f"E{i}" for i in range(1, 14)]}]),
    )
    assert out13.sentences[0].accepted is False
    assert "too_many_cited_events" in out13.sentences[0].reasons


def test_openai_adapter_handles_response_and_empty_content() -> None:
    reply: dict[str, Any] = {
        "choices": [{"message": {"content": '{"sentences": []}'}, "finish_reason": "stop"}]
    }

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=reply)

    llm = openai_llm("test-model", "http://localhost:8001/v1", transport=httpx.MockTransport(handler))
    assert llm("p") == '{"sentences": []}'

    reply["choices"] = [{"message": {"content": ""}, "finish_reason": "length"}]
    out = summarize(_timeline(), llm)
    assert out.status == "model_error"
    assert "empty answer (finish_reason=length)" in (out.error or "")

    with pytest.raises(ValueError, match="Unsupported LLM URL"):
        openai_llm("test-model", "file:///tmp")
