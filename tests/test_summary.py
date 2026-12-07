"""Clinical-course summary: prompt from timeline events only, sentence checks, endpoints. The model is a stub;
no model is called. Synthetic data only."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from doc2fhir_api.app import create_app
from doc2fhir_api.summary import build_prompt, check_sentence, ollama_llm, select_events, summarize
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
    assert check_sentence("Norepinephrine was started at 06:30 for septic shock.", [ne, sx]) == []
    # a derived number (a duration) is not in any event: rejected, even if arithmetically right
    assert check_sentence("Lactate fell over 36 hours.", [lac1, lac2]) == ["number_not_in_cited_events:36"]
    # "map" as an English word is not the MAP test
    assert check_sentence("The plan was to map the course of lactate.", [lac1]) == []
    assert check_sentence("Something happened.", []) == ["no_cited_events"]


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
    assert client.post("/api/runs/nope/summary").status_code == 404


def test_json_with_text_around_it_is_read() -> None:
    raw = (
        'Here is the summary:\n{"sentences": [{"text": "Lactate was 4.6 mmol/L.", "events": ["E1"]}]}\nDone.'
    )
    out = summarize(_timeline(), lambda _: raw)
    assert (out.status, out.accepted) == ("ok", 1)
    assert summarize(_timeline(), lambda _: "").error == "the model returned an empty answer"


class _Resp:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload

    def __enter__(self) -> _Resp:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def read(self) -> bytes:
        return json.dumps(self.payload).encode()


def test_ollama_adapter_turns_thinking_off_and_reports_an_empty_answer(monkeypatch: Any) -> None:
    """MedGemma 2 thinks by default; its reasoning can use the whole output budget and leave no answer."""
    sent: list[dict[str, Any]] = []
    reply: dict[str, Any] = {"response": '{"sentences": []}'}

    def fake_urlopen(req: Any, timeout: int) -> _Resp:
        sent.append(json.loads(req.data))
        return _Resp(reply)

    monkeypatch.setattr("doc2fhir_api.summary.urllib.request.urlopen", fake_urlopen)
    llm = ollama_llm("medgemma2:e4b")
    assert llm("p") == '{"sentences": []}'
    assert sent[0]["think"] is False and sent[0]["format"] == "json"

    reply.clear()
    reply.update({"response": "", "thinking": "x" * 9000, "done_reason": "length", "eval_count": 4096})
    out = summarize(_timeline(), llm)
    assert out.status == "model_error"
    assert "empty answer (done_reason=length, 4096 tokens generated, 9000 characters of thinking)" in (
        out.error or ""
    )
