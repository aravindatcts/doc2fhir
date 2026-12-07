# Local rules benchmark

Run from the repository root.

```bash
uv run python scripts/make_chart.py --days 3 --seed 42 -o out/baseline/chart.pdf
uv run doc2fhir-bench score out/baseline/chart.pdf --out out/baseline/report
uv run pytest tests/test_bench.py tests/test_rules_edge_cases.py
```

The seed-42 test chart had 25 pages and 584 answer-key items. The scorer's headline compares eligible in-scope catalog facts for labs, vitals and diagnoses. These results describe the rules-only arm for this one synthetic chart.

| Measure | Original run | After the diagnosis and flowsheet fixes |
| --- | ---: | ---: |
| Automatically accepted eligible facts | 184/549 | 464/549 |
| Headline recall | 34% | 85% |
| Headline precision | 99.5% | 100.0% |
| Flowsheet facts accepted | 1/283 | 281/283 |
| Lab table facts accepted | 64/129 | 64/129 |
| Narrative facts accepted | 114/132 | 114/132 |
| Unsafe headline acceptances | 1 | 0 |
| Wrong FHIR resources attributed by the scorer | 1 | 0 |

The focused regression fixtures independently specify expected values, holds, and evidence positions for the supported flowsheet and historical diagnosis. The benchmark test also checks that two offline replays of the same synthetic model recording produce identical results. Live hybrid accuracy remains to be measured with a larger document set and a named model configuration.
