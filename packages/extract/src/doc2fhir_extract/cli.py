"""doc2fhir-extract <file.pdf> [-o findings.json]"""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

from doc2fhir_extract.pipeline import extract_document


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="doc2fhir-extract", description="Extract cited findings from a PDF.")
    ap.add_argument("pdf", type=Path)
    ap.add_argument("-o", "--output", type=Path, help="findings.json path (default: <pdf>.findings.json)")
    args = ap.parse_args(argv)

    doc = extract_document(args.pdf)
    out = args.output or args.pdf.with_suffix(".findings.json")
    out.write_text(doc.model_dump_json(indent=2, exclude_none=True) + "\n")

    status = Counter(f.status.value for f in doc.findings)
    severity = Counter(i.severity.value for i in doc.issues)
    print(f"{args.pdf.name}: {doc.source.page_count} pages, {len(doc.findings)} findings {dict(status)}")
    print(f"issues: {dict(severity)}")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
