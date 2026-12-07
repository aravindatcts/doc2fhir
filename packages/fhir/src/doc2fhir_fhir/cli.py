"""doc2fhir-fhir: convert findings.json to FHIR, optionally validate and load.

doc2fhir-fhir convert findings.json -o bundle.json --report report.json
doc2fhir-fhir load findings.json --server http://localhost:8080/fhir [--assume-timezone America/Los_Angeles]
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from doc2fhir_contracts import FindingsDocument

from doc2fhir_fhir.client import FhirClient
from doc2fhir_fhir.loader import convert_and_load

DEFAULT_SERVER = "http://localhost:8080/fhir"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="doc2fhir-fhir")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, help_ in (("convert", "convert only (no server)"), ("load", "convert, validate and load")):
        p = sub.add_parser(name, help=help_)
        p.add_argument("findings", type=Path)
        p.add_argument("-o", "--bundle", type=Path, help="write the bundle of passing resources here")
        p.add_argument("--report", type=Path, help="conversion-report.json path")
        p.add_argument("--assume-timezone", help="IANA zone for stated times without a zone")
        if name == "load":
            p.add_argument("--server", default=DEFAULT_SERVER)
            p.add_argument("--no-validate", action="store_true")
        p.add_argument("-q", "--quiet", action="store_true", help="don't print progress to stderr")
        p.add_argument(
            "--emit-refuted-conditions",
            action="store_true",
            help="also convert negated diagnoses to Conditions with verificationStatus=refuted "
            "(default: skipped as negated_mention)",
        )
    args = ap.parse_args(argv)

    def say(message: str) -> None:
        if not args.quiet:
            print(message, file=sys.stderr, flush=True)

    doc = FindingsDocument.model_validate_json(args.findings.read_text())
    stem = args.findings.name.removesuffix(".json").removesuffix(".findings")
    report_path = args.report or args.findings.with_name(f"{stem}.conversion-report.json")
    bundle_path = args.bundle or args.findings.with_name(f"{stem}.bundle.json")

    if args.cmd == "convert":
        report, bundle = convert_and_load(
            doc,
            client=None,
            assume_timezone=args.assume_timezone,
            progress=say,
            emit_refuted_conditions=args.emit_refuted_conditions,
        )
    else:
        with FhirClient(args.server) as client:
            report, bundle = convert_and_load(
                doc,
                client=client,
                validate=not args.no_validate,
                assume_timezone=args.assume_timezone,
                progress=say,
                emit_refuted_conditions=args.emit_refuted_conditions,
            )

    bundle_path.write_text(json.dumps(bundle, indent=2) + "\n")
    report_path.write_text(report.model_dump_json(indent=2, exclude_none=True) + "\n")

    s = report.summary
    print(
        f"findings: {s.findings_total} total, {s.findings_converted} converted, {s.findings_skipped} skipped"
    )
    print(
        f"resources: {s.resources_total} total, {s.resources_held_back} held back, "
        f"{s.resources_loaded} loaded"
    )
    print(f"validation: {s.validation_errors} errors, {s.validation_warnings} warnings")
    print(f"outcomes: {dict(Counter(o.status.value for o in report.outcomes))}")
    print(f"wrote {bundle_path} and {report_path}")
    return 1 if s.resources_held_back else 0


if __name__ == "__main__":
    raise SystemExit(main())
