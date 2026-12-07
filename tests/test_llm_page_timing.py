"""scripts/llm_page_timing.py with a fake model (no Ollama)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest
from doc2fhir_extract.llm import CallStat, LLMConfig, RawExtraction

ROOT = Path(__file__).resolve().parents[1]


def _script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("llm_page_timing", ROOT / "scripts" / "llm_page_timing.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class FakeRunner:
    """One call per chunk; replies to chunks over 1000 characters are 'cut off' (lost)."""

    def __init__(self, cfg: LLMConfig) -> None:
        self.cfg = cfg
        self.calls: list[CallStat] = []
        self.unloaded = False

    def __call__(self, page_text: str) -> list[RawExtraction]:
        chunks = range(0, len(page_text), self.cfg.chunk_chars)
        self.calls += [CallStat(1.0, 100, self.cfg.chunk_chars <= 1000) for _ in chunks]
        q = "Lactate 4.2 mmol/L"
        if q not in page_text or self.cfg.chunk_chars > 1000:
            return []
        s = page_text.index(q)
        return [
            RawExtraction(
                "lab", q, {"name": "Lactate", "value": "4.2", "unit": "mmol/L"}, "match_exact", s, s + len(q)
            )
        ]

    def unload(self) -> None:
        self.unloaded = True


def test_compares_chunk_sizes_per_page_and_unloads(sample_pdf: Path) -> None:
    mod = _script()
    runners: list[FakeRunner] = []

    def make(cfg: LLMConfig, _say: object) -> FakeRunner:
        runners.append(FakeRunner(cfg))
        return runners[-1]

    messages: list[str] = []
    rows = mod.run(sample_pdf, [2], [1500, 100], LLMConfig(), make_runner=make, say=messages.append)
    big, small = rows
    assert (big.chunk_chars, big.calls_lost, big.findings) == (1500, 1, 0)
    assert small.chunk_chars == 100 and small.calls_lost == 0 and small.calls > big.calls
    assert (small.findings, small.accepted, small.confirmed_by_rules) == (1, 1, 1)
    assert runners[-1].unloaded and any("unloading" in m for m in messages)
    out = mod.table(rows)
    assert out.splitlines()[0].split()[:3] == ["chunk", "page", "time"] and len(out.splitlines()) == 3


def test_unknown_page_is_an_error(sample_pdf: Path) -> None:
    mod = _script()
    with pytest.raises(SystemExit, match="no page"):
        mod.run(sample_pdf, [9], [700], LLMConfig(), make_runner=lambda cfg, say: FakeRunner(cfg), say=print)
