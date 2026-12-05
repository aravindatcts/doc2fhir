"""PDF -> FindingsDocument (findings.json)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from doc2fhir_contracts import Channel, Extractor, FindingsDocument

from doc2fhir_extract import __version__, rules
from doc2fhir_extract.pdf import load_pdf


def extract_document(path: Path, *, extracted_at: str | None = None) -> FindingsDocument:
    loaded = load_pdf(Path(path))
    doc_id = loaded.source.document_id
    issues = list(loaded.issues)

    patient, patient_issues = rules.extract_patient(document_id=doc_id, pages=loaded.pages)
    issues.extend(patient_issues)

    findings = []
    for page in loaded.pages:
        page_findings, page_issues = rules.extract_page(document_id=doc_id, page=page)
        findings.extend(page_findings)
        issues.extend(page_issues)

    return FindingsDocument(
        extractor=Extractor(name="doc2fhir-extract", version=__version__, channels=[Channel.RULES]),
        extracted_at=extracted_at or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        source=loaded.source,
        patient=patient,
        findings=findings,
        issues=issues,
    )
