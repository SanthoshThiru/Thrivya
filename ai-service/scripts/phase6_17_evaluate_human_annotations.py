"""Validate blinded human annotations and evaluate the quarantined JD model.

Only APPROVED human annotations are used. Weak labels are never substituted.
Metrics are descriptive until a sufficient reviewed sample and governance review
are completed; this script never registers, approves, activates or deploys a model.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any

AI_DIR = Path(__file__).resolve().parents[1]
DEFAULT_ANNOTATIONS = AI_DIR / "reports" / "phase6_17_blinded_human_annotation_queue.csv"
DEFAULT_PREDICTIONS = AI_DIR / "reports" / "phase6_13_jd_skill_test_predictions.csv"
DEFAULT_REPORT = AI_DIR / "reports" / "phase6_17_human_annotation_benchmark.json"
MIN_PRELIMINARY_ROWS = 30
MIN_RELEASE_ROWS = 100
REQUIRED_FIELDS = {
    "record_id", "human_reviewed_required_skills_json", "review_status",
    "reviewer_id_or_initials",
}


def _load_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or not REQUIRED_FIELDS.issubset(set(reader.fieldnames)):
            raise ValueError(f"Annotation CSV is missing required columns: {sorted(REQUIRED_FIELDS)}")
        return list(reader)


def _skill_list(raw: str, record_id: str) -> list[str]:
    try:
        value = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{record_id}: human skill labels must be a JSON array.") from exc
    if not isinstance(value, list) or not value:
        raise ValueError(f"{record_id}: approved annotation must be a non-empty JSON array.")
    if any(not isinstance(item, str) or not item.strip() for item in value):
        raise ValueError(f"{record_id}: every skill must be a non-empty string.")
    cleaned = [item.strip() for item in value]
    normalized = [item.casefold() for item in cleaned]
    if len(normalized) != len(set(normalized)):
        raise ValueError(f"{record_id}: duplicate skill labels are not allowed.")
    return cleaned


def _labels(raw: str) -> list[str]:
    value = json.loads(raw or "[]")
    if not isinstance(value, list) or any(not isinstance(x, str) for x in value):
        raise ValueError("Prediction skill field is not a JSON string array.")
    return [x.strip() for x in value if x.strip()]


def _metrics(rows: list[tuple[set[str], set[str]]]) -> dict[str, Any]:
    labels = sorted(set().union(*(truth | pred for truth, pred in rows)))
    tp = fp = fn = 0
    per_label = []
    for label in labels:
        ltp = sum(label in truth and label in pred for truth, pred in rows)
        lfp = sum(label not in truth and label in pred for truth, pred in rows)
        lfn = sum(label in truth and label not in pred for truth, pred in rows)
        tp += ltp
        fp += lfp
        fn += lfn
        precision = ltp / (ltp + lfp) if ltp + lfp else 0.0
        recall = ltp / (ltp + lfn) if ltp + lfn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        per_label.append({"skill": label, "support": ltp + lfn, "precision": precision,
                          "recall": recall, "f1": f1, "false_positives": lfp,
                          "false_negatives": lfn})
    micro_p = tp / (tp + fp) if tp + fp else 0.0
    micro_r = tp / (tp + fn) if tp + fn else 0.0
    micro_f1 = 2 * micro_p * micro_r / (micro_p + micro_r) if micro_p + micro_r else 0.0
    macro_p = sum(x["precision"] for x in per_label) / len(per_label) if per_label else 0.0
    macro_r = sum(x["recall"] for x in per_label) / len(per_label) if per_label else 0.0
    macro_f1 = sum(x["f1"] for x in per_label) / len(per_label) if per_label else 0.0
    exact = sum(truth == pred for truth, pred in rows)
    return {
        "record_count": len(rows), "label_count": len(labels),
        "micro_precision": micro_p, "micro_recall": micro_r, "micro_f1": micro_f1,
        "macro_precision": macro_p, "macro_recall": macro_r, "macro_f1": macro_f1,
        "subset_accuracy": exact / len(rows) if rows else 0.0,
        "true_positive_mentions": tp, "false_positive_mentions": fp,
        "false_negative_mentions": fn, "per_label": per_label,
    }


def evaluate(annotations_path: Path = DEFAULT_ANNOTATIONS,
             predictions_path: Path = DEFAULT_PREDICTIONS) -> dict[str, Any]:
    annotations = _load_csv(annotations_path)
    with predictions_path.open("r", encoding="utf-8-sig", newline="") as handle:
        predictions = list(csv.DictReader(handle))
    pred_by_id: dict[str, set[str]] = {}
    for row in predictions:
        record_id = str(row.get("record_id", "")).strip()
        if not record_id or record_id in pred_by_id:
            raise ValueError("Prediction CSV contains a missing or duplicate record_id.")
        pred_by_id[record_id] = {skill.casefold() for skill in _labels(row.get("phase6_13_predicted_skills", "[]"))}

    seen: set[str] = set()
    approved: list[tuple[set[str], set[str]]] = []
    status_counts = {"APPROVED": 0, "REJECTED": 0, "PENDING": 0, "INVALID": 0}
    errors: list[str] = []
    reviewer_counts: dict[str, int] = {}
    for row in annotations:
        record_id = str(row.get("record_id", "")).strip()
        if not record_id or record_id in seen:
            errors.append(f"Missing or duplicate annotation record_id: {record_id or '<blank>'}")
            status_counts["INVALID"] += 1
            continue
        seen.add(record_id)
        status = str(row.get("review_status", "")).strip().upper()
        if status not in status_counts:
            errors.append(f"{record_id}: invalid review_status '{status}'.")
            status_counts["INVALID"] += 1
            continue
        status_counts[status] += 1
        if record_id not in pred_by_id:
            errors.append(f"{record_id}: no matching Phase 6.13 prediction.")
            status_counts["INVALID"] += 1
            continue
        if status == "APPROVED":
            reviewer = str(row.get("reviewer_id_or_initials", "")).strip()
            if not reviewer:
                errors.append(f"{record_id}: APPROVED row requires reviewer initials.")
                status_counts["INVALID"] += 1
                continue
            try:
                truth = {skill.casefold() for skill in _skill_list(row.get("human_reviewed_required_skills_json", ""), record_id)}
            except ValueError as exc:
                errors.append(str(exc))
                status_counts["INVALID"] += 1
                continue
            reviewer_counts[reviewer] = reviewer_counts.get(reviewer, 0) + 1
            approved.append((truth, pred_by_id[record_id]))

    unknown_ids = sorted(seen - set(pred_by_id))
    missing_ids = sorted(set(pred_by_id) - seen)
    metrics = _metrics(approved) if len(approved) >= MIN_PRELIMINARY_ROWS else None
    release_gate = len(approved) >= MIN_RELEASE_ROWS and status_counts["INVALID"] == 0
    if errors:
        status = "ANNOTATION_VALIDATION_ERRORS"
    elif len(approved) < MIN_PRELIMINARY_ROWS:
        status = "HUMAN_ANNOTATIONS_INSUFFICIENT_FOR_PRELIMINARY_METRICS"
    elif not release_gate:
        status = "PRELIMINARY_HUMAN_EVALUATION_AVAILABLE_RELEASE_GATE_BLOCKED"
    else:
        status = "HUMAN_EVALUATION_THRESHOLD_MET_REQUIRES_GOVERNANCE_REVIEW"

    return {
        "phase": "6.17",
        "status": status,
        "label_provenance": "HUMAN_REVIEWED_LABELS_ONLY; reviewer approval required",
        "annotation_file": str(annotations_path),
        "prediction_file": str(predictions_path),
        "counts": {
            "annotation_rows": len(annotations),
            "prediction_rows": len(pred_by_id),
            "approved_human_annotations": len(approved),
            "rejected": status_counts["REJECTED"],
            "pending": status_counts["PENDING"],
            "invalid": status_counts["INVALID"],
            "reviewer_counts": reviewer_counts,
            "missing_annotation_record_ids": len(missing_ids),
            "annotation_ids_without_prediction": len(unknown_ids),
        },
        "validation_errors": errors,
        "metrics_against_human_reviewed_labels": metrics,
        "release_gates": {
            "at_least_30_approved_rows_for_preliminary_metrics": len(approved) >= MIN_PRELIMINARY_ROWS,
            "at_least_100_approved_rows": len(approved) >= MIN_RELEASE_ROWS,
            "no_annotation_validation_errors": status_counts["INVALID"] == 0,
            "independent_reviewer_process_documented": False,
            "production_activation": False,
        },
        "governance": {
            "model_registered": False,
            "model_approved": False,
            "model_activated": False,
            "model_deployed": False,
            "database_modified": False,
            "taxonomy_modified": False,
            "note": "Meeting the row threshold does not itself establish independent ground truth or authorize production. Review annotation protocol, reviewer independence, label definitions, coverage and error cases before a separate release decision."
        },
        "limitations": [
            "Human labels are only as reliable as the reviewer protocol and reviewer expertise.",
            "A single reviewer does not establish inter-annotator agreement.",
            "Reviewers should not see weak labels or model predictions while annotating.",
            "Skill names should be normalized consistently; document synonyms and ambiguous cases.",
            "The Phase 6.13 model predicts a restricted vocabulary; report omitted skills and vocabulary coverage.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annotations", type=Path, default=DEFAULT_ANNOTATIONS)
    parser.add_argument("--predictions", type=Path, default=DEFAULT_PREDICTIONS)
    parser.add_argument("--output", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    if args.output.exists() and not args.overwrite:
        raise FileExistsError(f"Report already exists: {args.output}. Back it up and pass --overwrite.")
    result = evaluate(args.annotations, args.predictions)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("THRIVYA Phase 6.17 human-annotation benchmark")
    print(f"Annotation rows: {result['counts']['annotation_rows']}")
    print(f"Approved human annotations: {result['counts']['approved_human_annotations']}")
    print(f"Validation errors: {result['counts']['invalid']}")
    print(f"Status: {result['status']}")
    if result["metrics_against_human_reviewed_labels"] is not None:
        m = result["metrics_against_human_reviewed_labels"]
        print(f"Human-label micro F1: {m['micro_f1']:.4f}")
        print(f"Human-label macro F1: {m['macro_f1']:.4f}")
    print(f"Report: {args.output}")
    print("No model was trained, registered, approved, activated or deployed; no database/taxonomy was modified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
