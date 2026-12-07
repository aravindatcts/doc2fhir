"""End-to-end tests for the unified `doc2fhir` CLI command on synthetic PDFs."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from doc2fhir_cli.cli import main
from doc2fhir_contracts import AnswerKeyDocument, ConversionReport, FindingsDocument, FindingStatus
from doc2fhir_extract.ocr import OcrLine, PageOcrResult, PixelBBox

ROOT = Path(__file__).resolve().parents[1]


def _make_synthetic_chart(out_pdf: Path) -> AnswerKeyDocument:
    scripts_dir = str(ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    spec = importlib.util.spec_from_file_location("make_chart", ROOT / "scripts" / "make_chart.py")
    assert spec and spec.loader
    mod: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    _, _, ak = mod.generate_chart(out_pdf, days=3, seed=42)
    assert isinstance(ak, AnswerKeyDocument)
    return ak


def test_doc2fhir_cli_extract_and_convert(tmp_path: Path) -> None:
    pdf = tmp_path / "input" / "chart.pdf"
    out_dir = tmp_path / "out"
    ak = _make_synthetic_chart(pdf)

    rc = main([str(pdf), "--out-dir", str(out_dir)])
    assert rc == 0

    findings = FindingsDocument.model_validate_json((out_dir / "chart.findings.json").read_text())
    report = ConversionReport.model_validate_json((out_dir / "chart.conversion-report.json").read_text())
    bundle = json.loads((out_dir / "chart.bundle.json").read_text())

    assert findings.source.document_id == ak.metadata.document_id
    assert report.document_id == ak.metadata.document_id
    assert report.summary.findings_converted > 0
    assert bundle["resourceType"] == "Bundle"
    assert len(bundle["entry"]) > 0


def test_doc2fhir_cli_extract_only(tmp_path: Path) -> None:
    pdf = tmp_path / "chart.pdf"
    out_dir = tmp_path / "out_extract"
    ak = _make_synthetic_chart(pdf)

    rc = main([str(pdf), "--out-dir", str(out_dir), "--extract-only"])
    assert rc == 0

    findings = FindingsDocument.model_validate_json((out_dir / "chart.findings.json").read_text())
    assert findings.source.document_id == ak.metadata.document_id
    assert not (out_dir / "chart.bundle.json").exists()
    assert not (out_dir / "chart.conversion-report.json").exists()


def test_cli_optional_ocr_surfaces_boxed_candidates_without_auto_export(
    sample_pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_ocr(_page: object, page_number: int, _dpi: int) -> PageOcrResult:
        return PageOcrResult(
            page_number, 500, 500, [OcrLine("Lactate 9.3 mmol/L", PixelBBox(50, 50, 200, 80), 0.99)]
        )

    monkeypatch.setattr("doc2fhir_cli.runner.default_ocr_page", fake_ocr, raising=False)
    assert main([str(sample_pdf), "--out-dir", str(tmp_path), "--ocr"]) == 0
    findings = FindingsDocument.model_validate_json((tmp_path / "sample.findings.json").read_text())
    report = ConversionReport.model_validate_json((tmp_path / "sample.conversion-report.json").read_text())
    recovered = next(f for f in findings.findings if f.value == 9.3)
    assert recovered.status is FindingStatus.NEEDS_REVIEW
    assert recovered.status_reason == "ocr_source_requires_review"
    assert recovered.citations[0].bboxes
    assert any(out.finding_id == recovered.finding_id and out.status == "skipped" for out in report.outcomes)


def test_doc2fhir_console_script_entrypoint(tmp_path: Path) -> None:
    pdf = tmp_path / "chart.pdf"
    out_dir = tmp_path / "out_bin"
    _make_synthetic_chart(pdf)

    doc2fhir_bin = Path(sys.executable).parent / "doc2fhir"
    subprocess.run([str(doc2fhir_bin), str(pdf), "--out-dir", str(out_dir)], check=True)
    assert (out_dir / "chart.findings.json").exists()
    assert (out_dir / "chart.bundle.json").exists()
    assert (out_dir / "chart.conversion-report.json").exists()


def test_doc2fhir_cli_prints_progress_to_stderr_unless_quiet(tmp_path: Path, capsys: Any) -> None:
    pdf = tmp_path / "chart.pdf"
    _make_synthetic_chart(pdf)

    assert main([str(pdf), "--out-dir", str(tmp_path / "a")]) == 0
    captured = capsys.readouterr()
    assert "[0:00:0" in captured.err and "reading chart.pdf" in captured.err
    assert "converting" in captured.err and "FHIR resources mapped" in captured.err
    assert "reading" not in captured.out  # stdout keeps only the summary

    assert main([str(pdf), "--out-dir", str(tmp_path / "b"), "--quiet"]) == 0
    assert capsys.readouterr().err == ""


def test_negated_diagnosis_is_reported_not_converted_unless_requested(tmp_path: Path) -> None:
    from tests.fixtures import build_sample_pdf  # page 1: "No evidence of acute kidney injury."

    pdf = build_sample_pdf(tmp_path / "sample.pdf")

    def conditions_and_report(out: Path, *flags: str) -> tuple[list[dict[str, Any]], ConversionReport]:
        assert main([str(pdf), "--out-dir", str(out), "--quiet", *flags]) == 0
        bundle = json.loads((out / "sample.bundle.json").read_text())
        conds = [e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Condition"]
        report = ConversionReport.model_validate_json((out / "sample.conversion-report.json").read_text())
        return conds, report

    conds, report = conditions_and_report(tmp_path / "default")
    assert {c["verificationStatus"]["coding"][0]["code"] for c in conds} == {"confirmed"}
    assert [o.reason for o in report.outcomes if o.reason == "negated_mention"] == ["negated_mention"]

    conds, _ = conditions_and_report(tmp_path / "refuted", "--emit-refuted-conditions")
    refuted = [c for c in conds if c["verificationStatus"]["coding"][0]["code"] == "refuted"]
    assert [c["code"]["coding"][0]["code"] for c in refuted] == ["14669001"]
