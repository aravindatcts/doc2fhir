"""Tests for the parameterized synthetic chart generator and its AnswerKeyDocument output."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

from doc2fhir_contracts import AnswerKeyDocument, EdgeCaseTag
from doc2fhir_extract.pdf import load_pdf

ROOT = Path(__file__).resolve().parents[1]


def _load_make_chart() -> ModuleType:
    scripts_dir = str(ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    spec = importlib.util.spec_from_file_location("make_chart", ROOT / "scripts" / "make_chart.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _norm_ws(text: str) -> str:
    return " ".join(text.split())


def test_default_3day_chart_is_deterministic_and_grounded(tmp_path: Path) -> None:
    mc = _load_make_chart()
    pdf_a, ak_a_path, ak_a = mc.generate_chart(tmp_path / "a.pdf", days=3, seed=42)
    pdf_b, ak_b_path, ak_b = mc.generate_chart(tmp_path / "b.pdf", days=3, seed=42)

    # Byte-identical PDFs and matching document_id + answer-key items
    assert pdf_a.read_bytes() == pdf_b.read_bytes()
    assert ak_a.metadata.document_id == ak_b.metadata.document_id
    assert ak_a.items == ak_b.items
    assert ak_a.metadata.page_count >= 20

    # Round-trip JSON validation
    parsed = AnswerKeyDocument.model_validate_json(ak_a_path.read_text())
    assert parsed == ak_a

    # 100% of AnswerKeyItem quotes must appear on their cited 1-based page in pypdfium2 text
    loaded = load_pdf(pdf_a)
    assert loaded.source.page_count == ak_a.metadata.page_count
    assert loaded.source.document_id == ak_a.metadata.document_id
    page_texts = {p.page_number: _norm_ws(p.text) for p in loaded.pages}
    for item in ak_a.items:
        assert _norm_ws(item.quote) in page_texts[item.page], (
            f"{item.item_id}: quote {item.quote!r} not found on page {item.page}"
        )

    # All deliberate edge-case tags are represented in the baseline 3-day chart
    present_tags = {item.edge_case for item in ak_a.items if item.edge_case is not None}
    assert present_tags == set(EdgeCaseTag)


def test_long_chart_scales_past_100_pages_and_grounds_every_item(tmp_path: Path) -> None:
    mc = _load_make_chart()
    pdf_path, ak_path, ak = mc.generate_chart(tmp_path / "long.pdf", days=18, seed=42)

    assert ak.metadata.page_count >= 100
    assert len(ak.items) > 150
    assert AnswerKeyDocument.model_validate_json(ak_path.read_text()) == ak

    loaded = load_pdf(pdf_path)
    assert loaded.source.page_count == ak.metadata.page_count
    page_texts = {p.page_number: _norm_ws(p.text) for p in loaded.pages}
    for item in ak.items:
        assert _norm_ws(item.quote) in page_texts[item.page], (
            f"{item.item_id}: quote {item.quote!r} not found on page {item.page}"
        )


def test_make_chart_cli(tmp_path: Path) -> None:
    mc = _load_make_chart()
    out_pdf = tmp_path / "cli_chart.pdf"
    out_ak = tmp_path / "custom.answer-key.json"
    rc = mc.main(["--days", "3", "--seed", "7", "-o", str(out_pdf), "--answer-key", str(out_ak)])
    assert rc == 0
    assert out_pdf.exists()
    ak = AnswerKeyDocument.model_validate_json(out_ak.read_text())
    assert ak.metadata.seed == 7 and ak.metadata.days == 3
