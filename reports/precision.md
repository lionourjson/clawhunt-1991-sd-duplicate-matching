# Duplicate matching precision report

Dataset: `data/duplicate_pairs.json` (30 fictional, hand-authored pairs).
Threshold: `SD_DUP_SIM=0.88`.
Method: each pair is passed through the same `evaluate_pair` rule evaluator used by live candidate search; a pair is predicted duplicate when any rule matches.

| Measure | Result |
| --- | ---: |
| True positive | 10 |
| False positive | 0 |
| True negative | 20 |
| False negative | 0 |
| Precision | 100.0% |
| Recall | 100.0% |
| Acceptance target | Precision ≥ 90% |
| Target met | yes |

The small synthetic set is a deterministic rule check, not an estimate of production quality. It covers rule hits and constructed exclusions; production calibration requires a buyer approved labeled set.

Reproduce with `python -m scripts.evaluate_precision --output reports/precision.md`.
