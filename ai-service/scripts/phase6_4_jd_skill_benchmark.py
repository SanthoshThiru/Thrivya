"""Phase 6.4: build a human-validated JD skill benchmark and evaluate predictions.

Run from ai-service:
    python scripts/phase6_4_jd_skill_benchmark.py

Only rows explicitly marked APPROVED with a valid human-reviewed skill list and
reviewer initials are treated as ground truth. The dataset-generated skills are
reported only as weak-label baselines. Optional model predictions can be supplied
as a CSV with record_id and predicted_required_skills_json columns.

This script is offline and read-only with respect to PostgreSQL, model registry,
taxonomy mappings, and model artifacts.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
from collections import Counter
from pathlib import Path
from statistics import mean
from typing import Any

AI_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ANNOTATIONS = AI_ROOT / "reports/phase6_4_jd_annotations.csv"
DEFAULT_REPORT = AI_ROOT / "reports/phase6_4_jd_skill_benchmark.json"
DEFAULT_SCORED = AI_ROOT / "reports/phase6_4_jd_skill_benchmark_scored.csv"
ALLOWED_REVIEW_STATUSES = {"TODO", "APPROVED", "REJECTED", "NEEDS_REVIEW"}


def normalize_skill(value: Any) -> str:
    """Conservative comparison normalization; does not merge aliases/synonyms."""
    if value is None:
        return ""
    return " ".join(str(value).strip().casefold().split())


def parse_skill_list(value: Any, field_name: str) -> list[str]:
    if value is None or not str(value).strip():
        raise ValueError(f"{field_name} is empty; provide a JSON array.")
    try:
        parsed = json.loads(value) if isinstance(value, str) else value
    except json.JSONDecodeError as exc:
        raise ValueError(f"{field_name} is not valid JSON: {exc.msg}") from exc
    if not isinstance(parsed, list):
        raise ValueError(f"{field_name} must be a JSON array.")
    cleaned = []
    for item in parsed:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{field_name} must contain only non-empty strings.")
        cleaned.append(" ".join(item.strip().split()))
    # Deduplicate case-insensitively while preserving first spelling/order.
    result, seen = [], set()
    for item in cleaned:
        key = normalize_skill(item)
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise FileNotFoundError(f"Input CSV not found: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"CSV has no header: {path}")
        return list(reader)


def counts(gold: list[str], predicted: list[str]) -> dict[str, int | float]:
    g = {normalize_skill(x) for x in gold if normalize_skill(x)}
    p = {normalize_skill(x) for x in predicted if normalize_skill(x)}
    tp = len(g & p)
    fp = len(p - g)
    fn = len(g - p)
    precision = tp / (tp + fp) if tp + fp else (1.0 if not g else 0.0)
    recall = tp / (tp + fn) if tp + fn else (1.0 if not p else 0.0)
    f1 = (2 * precision * recall / (precision + recall)
          if precision + recall else 0.0)
    return {
        "true_positive": tp, "false_positive": fp, "false_negative": fn,
        "precision": precision, "recall": recall, "f1": f1,
    }


def aggregate(rows: list[dict[str, Any]], gold_key: str, pred_key: str) -> dict[str, Any]:
    totals = Counter()
    per_row = []
    for row in rows:
        result = counts(row[gold_key], row[pred_key])
        for key in ("true_positive", "false_positive", "false_negative"):
            totals[key] += int(result[key])
        per_row.append(result)
    tp, fp, fn = totals["true_positive"], totals["false_positive"], totals["false_negative"]
    precision = tp / (tp + fp) if tp + fp else (1.0 if fn == 0 else 0.0)
    recall = tp / (tp + fn) if tp + fn else (1.0 if fp == 0 else 0.0)
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "evaluated_records": len(rows),
        "micro": {
            "true_positive": tp, "false_positive": fp, "false_negative": fn,
            "precision": round(precision, 6), "recall": round(recall, 6),
            "f1": round(f1, 6),
        },
        "macro": {
            "precision": round(mean(x["precision"] for x in per_row), 6) if per_row else None,
            "recall": round(mean(x["recall"] for x in per_row), 6) if per_row else None,
            "f1": round(mean(x["f1"] for x in per_row), 6) if per_row else None,
        },
    }


def load_approved_annotations(path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    raw_rows = read_csv(path)
    required = {
        "record_id", "generated_required_skills_json",
        "human_reviewed_required_skills_json", "review_status",
        "reviewer_id_or_initials",
    }
    missing = required - set(raw_rows[0].keys() if raw_rows else [])
    if missing:
        raise ValueError(f"Annotation CSV missing columns: {sorted(missing)}")

    seen_ids = set()
    approved, errors = [], []
    status_counts = Counter()
    for line_number, row in enumerate(raw_rows, start=2):
        record_id = (row.get("record_id") or "").strip()
        if not record_id:
            errors.append({"line": line_number, "error": "record_id is blank"})
            continue
        if record_id in seen_ids:
            errors.append({"line": line_number, "record_id": record_id,
                           "error": "duplicate record_id"})
            continue
        seen_ids.add(record_id)
        status = (row.get("review_status") or "").strip().upper()
        status_counts[status or "BLANK"] += 1
        if status not in ALLOWED_REVIEW_STATUSES:
            errors.append({"line": line_number, "record_id": record_id,
                           "error": f"unsupported review_status: {status or 'BLANK'}"})
            continue
        if status != "APPROVED":
            continue
        reviewer = (row.get("reviewer_id_or_initials") or "").strip()
        if not reviewer:
            errors.append({"line": line_number, "record_id": record_id,
                           "error": "APPROVED row requires reviewer_id_or_initials"})
            continue
        try:
            human = parse_skill_list(
                row.get("human_reviewed_required_skills_json", ""),
                "human_reviewed_required_skills_json",
            )
            generated = parse_skill_list(
                row.get("generated_required_skills_json", "[]") or "[]",
                "generated_required_skills_json",
            )
        except ValueError as exc:
            errors.append({"line": line_number, "record_id": record_id,
                           "error": str(exc)})
            continue
        approved.append({
            "record_id": record_id,
            "title": (row.get("title") or "").strip(),
            "source": (row.get("source") or "").strip(),
            "human": human,
            "generated": generated,
            "reviewer": reviewer,
        })
    return approved, {
        "total_annotation_rows": len(raw_rows),
        "review_status_counts": dict(sorted(status_counts.items())),
        "approved_rows_usable": len(approved),
        "validation_errors": errors,
    }


def load_predictions(path: Path) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    rows = read_csv(path)
    required = {"record_id", "predicted_required_skills_json"}
    missing = required - set(rows[0].keys() if rows else [])
    if missing:
        raise ValueError(f"Prediction CSV missing columns: {sorted(missing)}")
    predictions, errors = {}, []
    for line_number, row in enumerate(rows, start=2):
        record_id = (row.get("record_id") or "").strip()
        if not record_id:
            errors.append({"line": line_number, "error": "record_id is blank"})
            continue
        if record_id in predictions:
            errors.append({"line": line_number, "record_id": record_id,
                           "error": "duplicate prediction record_id"})
            continue
        try:
            skills = parse_skill_list(
                row.get("predicted_required_skills_json", ""),
                "predicted_required_skills_json",
            )
        except ValueError as exc:
            errors.append({"line": line_number, "record_id": record_id,
                           "error": str(exc)})
            continue
        predictions[record_id] = {
            "skills": skills,
            "model_name": (row.get("model_name") or "UNSPECIFIED").strip(),
            "model_version": (row.get("model_version") or "UNSPECIFIED").strip(),
        }
    return predictions, {"prediction_rows": len(rows), "valid_predictions": len(predictions),
                         "validation_errors": errors}


def write_scored_csv(path: Path, scored: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = [
        "record_id", "title", "source", "reviewer",
        "human_required_skills_json", "weak_label_required_skills_json",
        "weak_label_precision", "weak_label_recall", "weak_label_f1",
        "model_name", "model_version", "model_required_skills_json",
        "model_precision", "model_recall", "model_f1",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(scored)


def build_benchmark(
    annotations_path: Path,
    predictions_path: Path | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    approved, annotation_audit = load_approved_annotations(annotations_path)
    weak_rows = [
        {"human": row["human"], "predicted": row["generated"]}
        for row in approved
    ]
    report: dict[str, Any] = {
        "report_name": "THRIVYA Phase 6.4 Human-Validated JD Skill Benchmark",
        "phase": "6.4",
        "scope": "Evaluation of approved human annotations; no model training or activation",
        "annotation_audit": annotation_audit,
        "ground_truth_policy": (
            "Only APPROVED rows with reviewer initials and valid human skill JSON "
            "are ground truth. TODO/REJECTED/NEEDS_REVIEW rows are excluded."
        ),
        "matching_policy": (
            "Case-insensitive whitespace-normalized exact skill-name matching. "
            "Aliases and semantic synonyms are not merged automatically."
        ),
        "weak_label_baseline": (
            aggregate(weak_rows, "human", "predicted")
            if approved else {"status": "WAITING_FOR_HUMAN_ANNOTATIONS"}
        ),
        "model_evaluation": {"status": "NOT_RUN"},
        "safety": {
            "database_mutated": False,
            "model_artifacts_modified": False,
            "model_trained": False,
            "model_activated": False,
            "taxonomy_mappings_changed": False,
        },
    }

    prediction_info = {}
    predictions: dict[str, dict[str, Any]] = {}
    if predictions_path is not None:
        predictions, prediction_info = load_predictions(predictions_path)
        eligible = [
            row for row in approved if row["record_id"] in predictions
        ]
        model_rows = [
            {"human": row["human"],
             "predicted": predictions[row["record_id"]]["skills"]}
            for row in eligible
        ]
        model_names = sorted({
            predictions[row["record_id"]]["model_name"] for row in eligible
        })
        model_versions = sorted({
            predictions[row["record_id"]]["model_version"] for row in eligible
        })
        report["model_evaluation"] = (
            {
                "status": "EVALUATED" if eligible else "NO_MATCHING_APPROVED_PREDICTIONS",
                "model_names": model_names,
                "model_versions": model_versions,
                "prediction_coverage": round(
                    len(eligible) / len(approved), 6
                ) if approved else 0.0,
                **aggregate(model_rows, "human", "predicted"),
            } if eligible else {
                "status": "NO_MATCHING_APPROVED_PREDICTIONS",
                "approved_annotations": len(approved),
                "valid_prediction_rows": len(predictions),
            }
        )
    report["prediction_input_audit"] = prediction_info or {"status": "NOT_SUPPLIED"}

    scored = []
    for row in approved:
        weak = counts(row["human"], row["generated"])
        prediction = (
            predictions.get(row["record_id"])
            if predictions_path is not None else None
        )
        model = counts(row["human"], prediction["skills"]) if prediction else None
        scored.append({
            "record_id": row["record_id"],
            "title": row["title"],
            "source": row["source"],
            "reviewer": row["reviewer"],
            "human_required_skills_json": json.dumps(row["human"], ensure_ascii=False),
            "weak_label_required_skills_json": json.dumps(row["generated"], ensure_ascii=False),
            "weak_label_precision": round(weak["precision"], 6),
            "weak_label_recall": round(weak["recall"], 6),
            "weak_label_f1": round(weak["f1"], 6),
            "model_name": prediction["model_name"] if prediction else "",
            "model_version": prediction["model_version"] if prediction else "",
            "model_required_skills_json": (
                json.dumps(prediction["skills"], ensure_ascii=False) if prediction else ""
            ),
            "model_precision": round(model["precision"], 6) if model else "",
            "model_recall": round(model["recall"], 6) if model else "",
            "model_f1": round(model["f1"], 6) if model else "",
        })
    return report, scored


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annotations", type=Path, default=DEFAULT_ANNOTATIONS)
    parser.add_argument("--predictions", type=Path, default=None,
                        help="Optional CSV with record_id and predicted_required_skills_json.")
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--scored-csv", type=Path, default=DEFAULT_SCORED)
    args = parser.parse_args()

    report, scored = build_benchmark(args.annotations, args.predictions)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    write_scored_csv(args.scored_csv, scored)

    audit = report["annotation_audit"]
    print("THRIVYA Phase 6.4 human-validated JD skill benchmark")
    print(f"Annotation rows: {audit['total_annotation_rows']}")
    print(f"Approved usable annotations: {audit['approved_rows_usable']}")
    print(f"Validation errors: {len(audit['validation_errors'])}")
    print(f"Weak-label baseline: {report['weak_label_baseline'].get('status', 'EVALUATED')}")
    print(f"Model evaluation: {report['model_evaluation']['status']}")
    print(f"Report written: {args.report.resolve()}")
    print(f"Scored CSV written: {args.scored_csv.resolve()}")
    print("No model was trained or activated; no database was modified.")
    return 0 if not audit["validation_errors"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
