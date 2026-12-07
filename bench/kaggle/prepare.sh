#!/usr/bin/env bash
# Build the folder to upload as a private Kaggle Dataset: doc2fhir wheels, the synthetic chart and its
# answer key, and the notebooks. Synthetic data only: never put real patient documents in this folder.
#
#   bench/kaggle/prepare.sh                       # -> bench/kaggle/dataset/
#   PDF=samples/other_chart.pdf bench/kaggle/prepare.sh
#
# Then upload bench/kaggle/dataset/ as a Kaggle Dataset named "doc2fhir-bench" (Kaggle UI: Datasets ->
# New Dataset), or with the kaggle CLI: kaggle datasets create -p bench/kaggle/dataset
set -euo pipefail
cd "$(dirname "$0")/../.."

OUT=bench/kaggle/dataset
PDF=${PDF:-samples/chart_5day_sepsis.pdf}
KEY="${PDF%.pdf}.answer-key.json"
[[ -f "$PDF" && -f "$KEY" ]] || {
  echo "missing $PDF or $KEY; generate it: uv run python scripts/make_chart.py --days 5 --seed 42 -o $PDF" >&2
  exit 1
}

rm -rf "$OUT"
mkdir -p "$OUT/wheels"
for pkg in doc2fhir-contracts doc2fhir-extract doc2fhir-fhir doc2fhir-bench; do
  uv build --wheel --package "$pkg" -o "$OUT/wheels" >/dev/null
done
cp "$PDF" "$KEY" bench/kaggle/record.ipynb bench/kaggle/record_tpu.ipynb "$OUT/"
cat >"$OUT/dataset-metadata.json" <<JSON
{
  "title": "doc2fhir-bench",
  "id": "YOUR_KAGGLE_USERNAME/doc2fhir-bench",
  "licenses": [{"name": "other"}],
  "description": "Synthetic clinical chart (no real patient data), its answer key, and doc2fhir wheels for benchmarking."
}
JSON
ls -1 "$OUT" "$OUT/wheels"
echo "ready: $OUT (set your username in dataset-metadata.json if you upload with the kaggle CLI)"
