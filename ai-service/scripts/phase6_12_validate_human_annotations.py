"""THRIVYA Phase 6.12: validate blind human annotations and evaluate on completion.

The evaluator compares only independently approved human labels with the exact
Phase 6.10 held-out predictions. Incomplete or invalid annotation queues never
produce aggregate performance metrics.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.metrics import precision_recall_fscore_support

AI_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_QUEUE = AI_ROOT / "reports" / "phase6_11_blind_human_annotation_queue.csv"
DEFAULT_COMPARISON = AI_ROOT / "reports" / "phase6_10_model_comparison.json"
DEFAULT_PREDICTIONS = AI_ROOT / "reports" / "phase6_10_test_predictions_comparison.csv"
DEFAULT_REPORT = AI_ROOT / "reports" / "phase6_12_human_ground_truth_evaluation.json"
DEFAULT_PER_LABEL = AI_ROOT / "reports" / "phase6_12_human_ground_truth_per_label.csv"
DEFAULT_PER_RECORD = AI_ROOT / "reports" / "phase6_12_human_ground_truth_per_record.csv"
ALLOWED_STATUSES = {"TODO", "IN_PROGRESS", "NEEDS_REVIEW", "REJECTED", "APPROVED"}


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise FileNotFoundError(f"Required file not found: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"CSV has no header: {path}")
        return list(reader)


def parse_json_string_array(raw: str, record_id: str) -> tuple[list[str] | None, str | None]:
    try:
        value = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None, f"{record_id}: human_reviewed_required_skills_json is not valid JSON"
    if not isinstance(value, list):
        return None, f"{record_id}: human-reviewed skills must be a JSON array"
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str) or not item.strip():
            return None, f"{record_id}: every skill must be a non-empty string"
        skill = item.strip()
        key = skill.casefold()
        if key in seen:
            return None, f"{record_id}: duplicate skill after case normalization: {skill}"
        seen.add(key)
        cleaned.append(skill)
    return cleaned, None


def _parse_prediction_cell(raw: str, record_id: str, column: str) -> list[str]:
    try:
        value = json.loads(raw or "[]")
    except json.JSONDecodeError as exc:
        raise ValueError(f"{record_id}: invalid JSON in {column}") from exc
    if not isinstance(value, list) or any(not isinstance(x, str) for x in value):
        raise ValueError(f"{record_id}: {column} must be a JSON string array")
    return value


def _metric_bundle(y_true: np.ndarray, y_pred: np.ndarray) -> dict[str, float]:
    p, r, f, _ = precision_recall_fscore_support(y_true, y_pred, average="micro", zero_division=0)
    mp, mr, mf, _ = precision_recall_fscore_support(y_true, y_pred, average="macro", zero_division=0)
    return {
        "micro_precision": float(p),
        "micro_recall": float(r),
        "micro_f1": float(f),
        "macro_precision": float(mp),
        "macro_recall": float(mr),
        "macro_f1": float(mf),
        "subset_accuracy": float(np.all(y_true == y_pred, axis=1).mean()),
    }


def evaluate_annotations(
    queue_path: Path = DEFAULT_QUEUE,
    comparison_path: Path = DEFAULT_COMPARISON,
    predictions_path: Path = DEFAULT_PREDICTIONS,
    report_path: Path = DEFAULT_REPORT,
    per_label_path: Path = DEFAULT_PER_LABEL,
    per_record_path: Path = DEFAULT_PER_RECORD,
    overwrite: bool = False,
) -> dict[str, Any]:
    outputs = [report_path, per_label_path, per_record_path]
    existing = [str(p) for p in outputs if p.exists()]
    if existing and not overwrite:
        raise FileExistsError("Phase 6.12 output already exists: " + ", ".join(existing) + ". Back up and use --overwrite intentionally.")

    queue = read_csv(queue_path)
    comparison = json.loads(comparison_path.read_text(encoding="utf-8"))
    if comparison.get("phase") != "6.10" or comparison.get("status") != "COMPARISON_COMPLETED_ON_SHARED_SILVER_TEST_SET":
        raise ValueError("A completed Phase 6.10 comparison report is required")
    vocabulary = comparison.get("shared_skill_vocabulary")
    if not isinstance(vocabulary, list) or not vocabulary or any(not isinstance(x, str) for x in vocabulary):
        raise ValueError("Phase 6.10 shared_skill_vocabulary is missing or invalid")
    canonical = {x.casefold(): x for x in vocabulary}

    predictions_rows = read_csv(predictions_path)
    predictions: dict[str, dict[str, list[str]]] = {}
    for row in predictions_rows:
        rid = (row.get("record_id") or "").strip()
        if not rid or rid in predictions:
            raise ValueError(f"Prediction file contains a blank or duplicate record_id: {rid!r}")
        predictions[rid] = {
            "esco": _parse_prediction_cell(row.get("esco_exact_phrase_predictions", "[]"), rid, "esco_exact_phrase_predictions"),
            "supervised": _parse_prediction_cell(row.get("supervised_predictions", "[]"), rid, "supervised_predictions"),
        }

    queue_by_id: dict[str, dict[str, str]] = {}
    validation_errors: list[str] = []
    approved_labels: dict[str, list[str]] = {}
    oov_counts: Counter[str] = Counter()
    approved_count = 0
    status_counts: Counter[str] = Counter()

    for row in queue:
        rid = (row.get("record_id") or "").strip()
        if not rid:
            validation_errors.append("Queue contains a blank record_id")
            continue
        if rid in queue_by_id:
            validation_errors.append(f"Duplicate queue record_id: {rid}")
            continue
        queue_by_id[rid] = row
        status = (row.get("review_status") or "").strip().upper()
        status_counts[status or "BLANK"] += 1
        if status not in ALLOWED_STATUSES:
            validation_errors.append(f"{rid}: unsupported review_status {status!r}")
            continue
        if status != "APPROVED":
            continue
        raw = (row.get("human_reviewed_required_skills_json") or "").strip()
        reviewer = (row.get("reviewer_id_or_initials") or "").strip()
        if not reviewer:
            validation_errors.append(f"{rid}: APPROVED row requires reviewer initials")
        if not raw:
            validation_errors.append(f"{rid}: APPROVED row requires a JSON skills array (use [] if none)")
            continue
        labels, error = parse_json_string_array(raw, rid)
        if error:
            validation_errors.append(error)
            continue
        assert labels is not None
        approved_count += 1
        approved_labels[rid] = labels
        for label in labels:
            if label.casefold() not in canonical:
                oov_counts[label] += 1

    queue_ids = set(queue_by_id)
    prediction_ids = set(predictions)
    missing_predictions = sorted(queue_ids - prediction_ids)
    extra_predictions = sorted(prediction_ids - queue_ids)
    if missing_predictions:
        validation_errors.append(f"{len(missing_predictions)} queue records are missing from Phase 6.10 predictions")
    if extra_predictions:
        validation_errors.append(f"{len(extra_predictions)} prediction records are absent from the annotation queue")

    total = len(queue_by_id)
    complete = total > 0 and approved_count == total and not validation_errors
    if validation_errors:
        status = "ANNOTATION_VALIDATION_FAILED"
    elif complete:
        status = "HUMAN_GROUND_TRUTH_EVALUATION_COMPLETED"
    else:
        status = "WAITING_FOR_COMPLETE_HUMAN_ANNOTATIONS"

    report: dict[str, Any] = {
        "phase": "6.12",
        "status": status,
        "evaluation_basis": "independently approved human annotations; metrics are limited to the Phase 6.10 shared skill vocabulary",
        "queue_record_count": total,
        "approved_annotation_count": approved_count,
        "remaining_annotation_count": max(total - approved_count, 0),
        "annotation_coverage": float(approved_count / total) if total else 0.0,
        "review_status_counts": dict(sorted(status_counts.items())),
        "shared_skill_vocabulary_count": len(vocabulary),
        "out_of_vocabulary_human_skill_mentions": int(sum(oov_counts.values())),
        "out_of_vocabulary_skill_frequency": dict(sorted(oov_counts.items(), key=lambda x: (-x[1], x[0].casefold()))),
        "validation_errors": validation_errors,
        "metrics": None,
        "interpretation": (
            "Human annotations outside the 33-label Phase 6.10 vocabulary are preserved and reported, "
            "but excluded from these closed-vocabulary metrics. They must not be interpreted as skills the model can detect."
        ),
        "outputs": {
            "report_json": str(report_path),
            "per_label_csv": str(per_label_path),
            "per_record_csv": str(per_record_path),
        },
        "deployment": {"model_activated": False, "database_modified": False, "taxonomy_modified": False},
    }

    per_label_rows: list[dict[str, Any]] = []
    per_record_rows: list[dict[str, Any]] = []
    if complete:
        labels = list(vocabulary)
        index = {label.casefold(): i for i, label in enumerate(labels)}
        ids = list(queue_by_id)
        y_true = np.zeros((len(ids), len(labels)), dtype=np.int8)
        y_esco = np.zeros_like(y_true)
        y_supervised = np.zeros_like(y_true)
        for row_i, rid in enumerate(ids):
            human_all = approved_labels[rid]
            human_in_vocab = sorted({canonical[x.casefold()] for x in human_all if x.casefold() in canonical}, key=str.casefold)
            human_oov = sorted({x for x in human_all if x.casefold() not in canonical}, key=str.casefold)
            esco = sorted({canonical[x.casefold()] for x in predictions[rid]["esco"] if x.casefold() in canonical}, key=str.casefold)
            supervised = sorted({canonical[x.casefold()] for x in predictions[rid]["supervised"] if x.casefold() in canonical}, key=str.casefold)
            for value in human_in_vocab:
                y_true[row_i, index[value.casefold()]] = 1
            for value in esco:
                y_esco[row_i, index[value.casefold()]] = 1
            for value in supervised:
                y_supervised[row_i, index[value.casefold()]] = 1
            per_record_rows.append({
                "record_id": rid,
                "title": queue_by_id[rid].get("title", ""),
                "human_required_skills_in_shared_vocabulary": json.dumps(human_in_vocab, ensure_ascii=False),
                "human_required_skills_out_of_vocabulary": json.dumps(human_oov, ensure_ascii=False),
                "esco_exact_phrase_predictions": json.dumps(esco, ensure_ascii=False),
                "supervised_predictions": json.dumps(supervised, ensure_ascii=False),
            })
        metrics = {
            "esco_exact_phrase_baseline": _metric_bundle(y_true, y_esco),
            "phase6_9_supervised_model": _metric_bundle(y_true, y_supervised),
        }
        metrics["supervised_minus_esco"] = {
            key: metrics["phase6_9_supervised_model"][key] - metrics["esco_exact_phrase_baseline"][key]
            for key in metrics["esco_exact_phrase_baseline"]
        }
        for i, label in enumerate(labels):
            esco_p, esco_r, esco_f, esco_support = precision_recall_fscore_support(y_true[:, i], y_esco[:, i], average="binary", zero_division=0)
            ml_p, ml_r, ml_f, ml_support = precision_recall_fscore_support(y_true[:, i], y_supervised[:, i], average="binary", zero_division=0)
            per_label_rows.append({
                "skill": label,
                "human_support": int(y_true[:, i].sum()),
                "esco_precision": float(esco_p), "esco_recall": float(esco_r), "esco_f1": float(esco_f),
                "esco_false_positives": int(((y_esco[:, i] == 1) & (y_true[:, i] == 0)).sum()),
                "esco_false_negatives": int(((y_esco[:, i] == 0) & (y_true[:, i] == 1)).sum()),
                "supervised_precision": float(ml_p), "supervised_recall": float(ml_r), "supervised_f1": float(ml_f),
                "supervised_false_positives": int(((y_supervised[:, i] == 1) & (y_true[:, i] == 0)).sum()),
                "supervised_false_negatives": int(((y_supervised[:, i] == 0) & (y_true[:, i] == 1)).sum()),
            })
        report["metrics"] = metrics
        report["metrics_record_count"] = len(ids)
        report["metrics_label_count"] = len(labels)
        report["evaluation_warning"] = "These metrics use human-reviewed labels, but only the shared 33-label vocabulary. Inspect OOV labels before making release decisions."

    report_path.parent.mkdir(parents=True, exist_ok=True)
    per_label_path.parent.mkdir(parents=True, exist_ok=True)
    per_record_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if complete:
        with per_label_path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(per_label_rows[0]))
            writer.writeheader(); writer.writerows(per_label_rows)
        with per_record_path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(per_record_rows[0]))
            writer.writeheader(); writer.writerows(per_record_rows)
    else:
        # Do not leave stale metric CSVs that could be mistaken for this run.
        for path in (per_label_path, per_record_path):
            if path.exists():
                path.unlink()
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queue", type=Path, default=DEFAULT_QUEUE)
    parser.add_argument("--comparison", type=Path, default=DEFAULT_COMPARISON)
    parser.add_argument("--predictions", type=Path, default=DEFAULT_PREDICTIONS)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--per-label", type=Path, default=DEFAULT_PER_LABEL)
    parser.add_argument("--per-record", type=Path, default=DEFAULT_PER_RECORD)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = evaluate_annotations(args.queue, args.comparison, args.predictions, args.report, args.per_label, args.per_record, args.overwrite)
    except (FileNotFoundError, FileExistsError, ValueError, KeyError) as exc:
        print(f"PHASE 6.12 BLOCKED: {exc}", file=sys.stderr)
        return 2
    print("THRIVYA Phase 6.12 human annotation validation and evaluation")
    print(f"Records: {result['queue_record_count']}")
    print(f"Approved annotations: {result['approved_annotation_count']}")
    print(f"Remaining annotations: {result['remaining_annotation_count']}")
    print(f"Coverage: {result['annotation_coverage']:.1%}")
    print(f"Status: {result['status']}")
    if result["metrics"] is not None:
        for name, metrics in result["metrics"].items():
            print(f"{name}:")
            for metric, value in metrics.items():
                print(f"  {metric}: {value:.4f}")
    else:
        print("Metrics: NOT CALCULATED; all 457 rows must be validly approved first.")
    print(f"Report: {args.report.resolve()}")
    if result["validation_errors"]:
        print(f"Validation errors: {len(result['validation_errors'])}")
        return 2
    print("No model trained or activated; no database/taxonomy modified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
