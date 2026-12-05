from __future__ import annotations

from pathlib import Path

import pytest
from doc2fhir_contracts import FindingsDocument
from doc2fhir_extract.pdf import LoadedDocument, load_pdf
from doc2fhir_extract.pipeline import extract_document

from tests.fixtures import build_sample_pdf

FIXED_TIME = "2026-12-05T00:00:00Z"


@pytest.fixture(scope="session")
def sample_pdf(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_sample_pdf(tmp_path_factory.mktemp("pdf") / "sample.pdf", blank_last_page=True)


@pytest.fixture(scope="session")
def loaded(sample_pdf: Path) -> LoadedDocument:
    return load_pdf(sample_pdf)


@pytest.fixture(scope="session")
def findings_doc(sample_pdf: Path) -> FindingsDocument:
    return extract_document(sample_pdf, extracted_at=FIXED_TIME)
