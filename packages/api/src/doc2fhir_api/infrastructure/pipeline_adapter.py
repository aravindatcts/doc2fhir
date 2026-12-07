"""Extraction runner adapters implementing `ExtractionPort`."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from doc2fhir_cli.runner import RunResult, run_pdf
from doc2fhir_extract.llm import LLMConfig

from doc2fhir_api.application.ports import ExtractionOutput, ProgressCallback

PdfRunner = Callable[[Path, Path], RunResult]


class PipelineExtractionAdapter:
    """Runs `doc2fhir_cli.runner.run_pdf` with LLM enabled and offline FHIR conversion (never writes HAPI)."""

    def __init__(self, *, extract_model: str, ollama_url: str, enable_ocr: bool = False) -> None:
        self._extract_model = extract_model
        self._ollama_url = ollama_url
        self._enable_ocr = enable_ocr

    def run(
        self, pdf_path: Path, out_dir: Path, *, progress: ProgressCallback | None = None
    ) -> ExtractionOutput:
        llm_cfg = LLMConfig(model=self._extract_model, ollama_url=self._ollama_url)
        res = run_pdf(
            pdf_path,
            out_dir=out_dir,
            use_llm=True,
            use_ocr=self._enable_ocr,
            load=False,
            llm_config=llm_cfg,
            progress=progress,
        )
        return ExtractionOutput(
            findings_path=res.findings_path,
            bundle_path=res.bundle_path,
            report_path=res.report_path,
        )


class CallableExtractionAdapter:
    """Wraps an injected `PdfRunner` callable (primarily for tests)."""

    def __init__(self, fn: PdfRunner) -> None:
        self._fn = fn

    def run(
        self, pdf_path: Path, out_dir: Path, *, progress: ProgressCallback | None = None
    ) -> ExtractionOutput:
        _ = progress
        res = self._fn(pdf_path, out_dir)
        return ExtractionOutput(
            findings_path=res.findings_path,
            bundle_path=res.bundle_path,
            report_path=res.report_path,
        )
