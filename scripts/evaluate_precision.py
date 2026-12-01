"""Reproduce precision/recall from the checked-in fictional pair set."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.duplicate_matching import SIMILARITY_THRESHOLD, evaluate_pair


def build_report(dataset_path: Path) -> str:
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    defaults = dataset["defaults"]
    pairs = dataset["pairs"]
    if len(pairs) != 30 or len({pair["id"] for pair in pairs}) != len(pairs):
        raise ValueError("expected 30 uniquely identified pairs")
    tp = fp = tn = fn = 0
    outcomes: list[tuple[str, bool, bool]] = []
    for pair in pairs:
        left = {**defaults, **pair["left"]}
        right = {**defaults, **pair["right"]}
        predicted = bool(evaluate_pair(left, right)["matched_rules"])
        expected = bool(pair["expected_duplicate"])
        outcomes.append((pair["id"], expected, predicted))
        if expected and predicted:
            tp += 1
        elif predicted:
            fp += 1
        elif expected:
            fn += 1
        else:
            tn += 1
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    mismatches = [(case_id, expected, predicted) for case_id, expected, predicted in outcomes if expected != predicted]
    lines = [
        "# Duplicate matching precision report",
        "",
        "Dataset: `data/duplicate_pairs.json` (30 fictional, hand-authored pairs).",
        f"Threshold: `SD_DUP_SIM={SIMILARITY_THRESHOLD:.2f}`.",
        "Method: each pair is passed through the same `evaluate_pair` rule evaluator used by live candidate search; a pair is predicted duplicate when any rule matches.",
        "",
        "| Measure | Result |",
        "| --- | ---: |",
        f"| True positive | {tp} |",
        f"| False positive | {fp} |",
        f"| True negative | {tn} |",
        f"| False negative | {fn} |",
        f"| Precision | {precision:.1%} |",
        f"| Recall | {recall:.1%} |",
        "| Acceptance target | Precision ≥ 90% |",
        f"| Target met | {'yes' if precision >= 0.90 else 'no'} |",
        "",
        "The small synthetic set is a deterministic rule check, not an estimate of production quality. It covers rule hits and constructed exclusions; production calibration requires a buyer approved labeled set.",
        "",
        "Reproduce with `python -m scripts.evaluate_precision --output reports/precision.md`.",
    ]
    if mismatches:
        lines.extend(["", "## Mismatches", "", "| Pair | Expected duplicate | Predicted duplicate |", "| --- | --- | --- |"])
        lines.extend(f"| {case_id} | {expected} | {predicted} |" for case_id, expected, predicted in mismatches)
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, default=Path("data/duplicate_pairs.json"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = build_report(args.dataset)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report, encoding="utf-8")
    print(report, end="")


if __name__ == "__main__":
    main()
