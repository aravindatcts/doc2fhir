"""Extract the explicitly headed, dated ICU vitals flowsheet layout."""

from __future__ import annotations

import re

from doc2fhir_contracts import (
    Channel,
    Citation,
    Coding,
    Finding,
    FindingKind,
    FindingStatus,
    Issue,
    Severity,
    Stage,
)

from doc2fhir_extract import catalog
from doc2fhir_extract.context import Line, to_iso_date
from doc2fhir_extract.grounding import make_citation
from doc2fhir_extract.ids import finding_id
from doc2fhir_extract.pdf import PageText

_TITLE = re.compile(r"^ICU FLOWSHEET - VITAL SIGNS - (?P<date>\d{1,2}/\d{1,2}/\d{4})\s*$", re.I)
_HEADER = re.compile(
    r"^\s*Time\s+(?P<hr>HR)\s+(?P<bp>BP\s*\(mmHg\))\s+(?P<map>MAP)\s+(?P<rr>RR)\s+"
    r"(?P<temp>Temp\s+C)\s+(?P<spo2>SpO2\s*%)\s+O2\s+device\s+(?P<gcs>GCS)\s+UOP\s+mL/h\s*$",
    re.I,
)
_ROW = re.compile(
    r"^\s*(?P<time>(?:[01]?\d|2[0-3]):[0-5]\d)\s+(?P<hr>\d+)\s+"
    r"(?P<bp>(?P<sys>\d+)/(?P<dia>\d+))\s+(?P<map>\d+)\s+(?P<rr>\d+)\s+"
    r"(?P<temp>\d+(?:\.\d+)?)\s+(?P<spo2>\d+)\s+[A-Za-z][\w ./%-]*?\s+"
    r"(?P<gcs>\d+)\s+\d+\s*$"
)
_STARTS_WITH_TIME = re.compile(r"^\s*\d{1,2}:\d{2}\b")
_CONCEPTS = {concept.key: concept for concept in catalog.MEASUREMENTS}
_COLUMNS = (
    ("hr", "heart_rate", "/min", None),
    ("map", "mean_arterial_pressure", "mm[Hg]", None),
    ("rr", "respiratory_rate", "/min", None),
    ("temp", "body_temperature", "Cel", "C"),
    ("spo2", "spo2", "%", "%"),
    ("gcs", "gcs_total", "{score}", None),
)


def extract_flowsheet(
    document_id: str, page: PageText, lines: list[Line]
) -> tuple[list[Finding], list[Issue], set[int]]:
    findings: list[Finding] = []
    issues: list[Issue] = []
    rows: set[int] = set()
    title = next(((line, m) for line in lines[:4] if (m := _TITLE.fullmatch(line.text))), None)
    if title is None or (date := to_iso_date(title[1]["date"])) is None:
        return findings, issues, rows
    header_row = next(((i, m) for i, line in enumerate(lines) if (m := _HEADER.fullmatch(line.text))), None)
    if header_row is None:
        return findings, issues, rows
    header_index, header_match = header_row
    header = lines[header_index]

    def citation(line: Line, match: re.Match[str], group: str) -> Citation:
        start, end = match.span(group)
        return make_citation(
            document_id=document_id,
            page=page,
            start=line.start + start,
            end=line.start + end,
            channel=Channel.RULES,
        )

    date_citation = citation(*title, "date")
    columns: list[tuple[str, str, Coding, str, str | None]] = [
        (group, group, _CONCEPTS[key].codes_by_ucum[ucum], ucum, unit) for group, key, ucum, unit in _COLUMNS
    ]
    columns.extend(
        (
            ("sys", "bp", catalog.SYSTOLIC_BP, "mm[Hg]", "mmHg"),
            ("dia", "bp", catalog.DIASTOLIC_BP, "mm[Hg]", "mmHg"),
        )
    )
    header_citations = {column: citation(header, header_match, column) for column in header_match.groupdict()}
    for line in lines[header_index + 1 :]:
        if set(line.text) <= {"-", " "}:
            continue
        if not _STARTS_WITH_TIME.match(line.text):
            break
        rows.add(line.start)
        row = _ROW.fullmatch(line.text)
        if row is None:
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    stage=Stage.EXTRACT,
                    code="flowsheet_row_not_parsed",
                    message="A flowsheet row did not match its stated columns.",
                    page=page.page_number,
                )
            )
            continue
        time_citation = citation(line, row, "time")
        cells = {column: citation(line, row, column) for column in header_citations}
        for group, column, code, ucum, unit in columns:
            cell = cells[column]
            findings.append(
                Finding(
                    finding_id=finding_id(
                        document_id,
                        page.page_number,
                        cell.char_start,
                        cell.char_end,
                        FindingKind.VITAL,
                        code.code,
                    ),
                    kind=FindingKind.VITAL,
                    label=code.display or column,
                    code=code,
                    value=float(row[group]),
                    value_text=row[group],
                    unit=unit,
                    unit_ucum=ucum,
                    effective_time=f"{date}T{row['time'].zfill(5)}:00",
                    status=FindingStatus.ACCEPTED,
                    attributes={"effective_time_source": "page_date", "stated_time": row["time"]},
                    citations=[cell, header_citations[column], time_citation, date_citation],
                )
            )
    return findings, issues, rows
