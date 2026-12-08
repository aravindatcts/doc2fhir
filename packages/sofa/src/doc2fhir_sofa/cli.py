"""Standalone CLI for deterministic daily SOFA-1 (Sepsis-3) and SOFA-2 (2025) scoring."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Literal, cast

from doc2fhir_fhir.client import DEFAULT_SERVER

from doc2fhir_sofa.aggregator import compute_sofa_from_bundle
from doc2fhir_sofa.fetcher import compute_sofa_from_server
from doc2fhir_sofa.models import ALL_ORGANS, BaselineMode, SofaGuideline, SofaReport

_GUIDELINES: tuple[SofaGuideline, ...] = ("sofa-1996-sepsis3", "sofa-2-2025")
_BASELINES: tuple[BaselineMode, ...] = ("first_day", "zero")
_ORGAN_ABBR: dict[str, str] = {
    "respiration": "Resp",
    "coagulation": "Coag",
    "liver": "Livr",
    "cardiovascular": "Card",
    "cns": "CNS",
    "renal": "Renl",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="doc2fhir-sofa",
        description=(
            "Compute deterministic daily SOFA-1 (Sepsis-3) or SOFA-2 (2025) scores "
            "from a FHIR R4 server (read-only) or a local FHIR R4 Bundle JSON file."
        ),
    )
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--bundle", type=Path, help="Path to a local FHIR R4 Bundle JSON file")
    src.add_argument("--patient", type=str, help="FHIR Patient ID to query read-only from --server")

    parser.add_argument(
        "--server",
        type=str,
        default=DEFAULT_SERVER,
        help=f"FHIR R4 server base URL for --patient mode (default: {DEFAULT_SERVER})",
    )
    parser.add_argument(
        "--guideline",
        choices=_GUIDELINES,
        default="sofa-1996-sepsis3",
        help="Clinical guideline profile (default: sofa-1996-sepsis3)",
    )
    parser.add_argument(
        "--baseline",
        choices=_BASELINES,
        default="first_day",
        help="Baseline mode for Sepsis-3 delta >= 2 alert (default: first_day)",
    )
    parser.add_argument(
        "--allow-spo2-fallback",
        action="store_true",
        help="Allow SpO2/FiO2 fallback when PaO2/FiO2 is absent under sofa-1996-sepsis3 (flagged)",
    )
    parser.add_argument(
        "--assume-room-air-fio2",
        action="store_true",
        help="Assume FiO2 = 0.21 when PaO2 or SpO2 is present without documented FiO2 (flagged)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="emit_json",
        help="Print full SofaReport JSON to stdout instead of the summary table",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Write full SofaReport JSON to this path (UTF-8)",
    )
    return parser


def format_report_summary(report: SofaReport) -> str:
    """Render a compact, readable clinical daily SOFA summary table."""
    lines: list[str] = []
    patient_desc = "unknown"
    if report.patient is not None:
        parts = [report.patient.id]
        if report.patient.name:
            parts.append(report.patient.name)
        if report.patient.mrn:
            parts.append(f"MRN {report.patient.mrn}")
        patient_desc = " · ".join(parts)

    lines.append(f"SOFA Report ({report.guideline})")
    lines.append(f"Patient:  {patient_desc}")
    baseline_str = (
        f"{report.baseline_mode} (score={report.baseline_score})"
        if report.baseline_score is not None
        else report.baseline_mode
    )
    lines.append(
        f"Source:   {report.source_mode} · FHIR server: {report.fhir_server.status} · "
        f"Baseline: {baseline_str}"
    )

    if not report.days:
        lines.append("Days:     0 scored days")
    else:
        organ_hdr = " ".join(f"{_ORGAN_ABBR[k]:>4}" for k in ALL_ORGANS)
        lines.append("")
        lines.append(
            f"{'Date':<10}  {'Total':>5}  {'Range':>7}  {'Org':>3}  {organ_hdr}  {'Delta':>5}  Alert"
        )
        lines.append("-" * 80)
        for day in report.days:
            cells = " ".join(
                f"{day.organs[k].score:>4}" if day.organs[k].score is not None else "   -" for k in ALL_ORGANS
            )
            delta_str = f"{day.delta_from_baseline:+d}" if day.delta_from_baseline is not None else "   -"
            rng = f"{day.min_possible_total}-{day.max_possible_total}"
            alert_str = "SEPSIS-3 (>=2)" if day.sepsis3_alert else ""
            lines.append(
                f"{day.date:<10}  {day.total_score:>5}  {rng:>7}  "
                f"{day.measured_domains}/6  {cells}  {delta_str:>5}  {alert_str}"
            )

    if report.issues:
        lines.append("")
        lines.append(f"Issues ({len(report.issues)}):")
        for issue in report.issues[:10]:
            prefix = f"[{issue.severity.upper()}]"
            where = f" ({issue.date})" if issue.date else ""
            lines.append(f"  {prefix}{where} {issue.code}: {issue.message}")
        if len(report.issues) > 10:
            lines.append(f"  ... and {len(report.issues) - 10} more (inspect --json output)")

    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    guideline = cast(Literal["sofa-1996-sepsis3", "sofa-2-2025"], args.guideline)
    baseline = cast(Literal["first_day", "zero"], args.baseline)

    if args.bundle is not None:
        try:
            raw = json.loads(args.bundle.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"error: failed to read bundle {args.bundle}: {exc}", file=sys.stderr)
            return 1
        if not isinstance(raw, dict):
            print(f"error: bundle {args.bundle} must be a JSON object", file=sys.stderr)
            return 1
        report = compute_sofa_from_bundle(
            raw,
            guideline=guideline,
            baseline_mode=baseline,
            allow_spo2_fallback=args.allow_spo2_fallback,
            assume_room_air_fio2=args.assume_room_air_fio2,
        )
    else:
        try:
            report = compute_sofa_from_server(
                args.server,
                args.patient,
                guideline=guideline,
                baseline_mode=baseline,
                allow_spo2_fallback=args.allow_spo2_fallback,
                assume_room_air_fio2=args.assume_room_air_fio2,
            )
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1

    payload = report.model_dump_json(indent=2) + "\n"
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload, encoding="utf-8")

    if args.emit_json:
        sys.stdout.write(payload)
    else:
        print(format_report_summary(report))

    if report.fhir_server.status == "unavailable":
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
