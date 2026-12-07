"""Write every synthetic sample PDF to samples/ so they can be opened and reviewed.

The PDFs are built from code (tests/fixtures.py, the spike S0 documents and scripts/make_chart.py),
so nothing binary is committed; samples/ is git-ignored. No real patient data.

    uv run python scripts/make_samples.py [OUT_DIR]
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "spikes" / "s0_langextract"))

from documents import DOCUMENTS, build_pdf  # noqa: E402
from make_chart import build_chart  # noqa: E402

from tests.fixtures import build_rotated_pdf, build_sample_pdf  # noqa: E402


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "samples"
    (out / "tests").mkdir(parents=True, exist_ok=True)
    (out / "spike_s0").mkdir(parents=True, exist_ok=True)

    written = [
        # Same arguments as the sample_pdf fixture in tests/conftest.py.
        build_sample_pdf(out / "tests" / "sample.pdf", blank_last_page=True),
        build_rotated_pdf(out / "tests" / "rotated.pdf"),
        *(build_pdf(doc, out / "spike_s0") for doc in DOCUMENTS),
        build_chart(out / "chart_3day_sepsis.pdf"),
    ]
    for path in written:
        print(path.relative_to(ROOT) if path.is_relative_to(ROOT) else path)


if __name__ == "__main__":
    main()
