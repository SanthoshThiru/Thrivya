"""Phase 6.7: detailed evaluation and error analysis for JD skill extraction.

Run from ai-service:
    python scripts/phase6_7_jd_skill_error_analysis.py

Only human-approved annotation rows are used as ground truth. The script
compares the Phase 6.5 prediction CSV using exact, case-insensitive skill-name
matching. It does not train or activate a model.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from statistics import mean
from typing import Any

AI_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ANNOTATIONS = AI_ROOT / "reports" / "phase6_4_jd_annotations.csv"
DEFAULT_PREDICTIONS = AI_ROOT / "reports" / "phase6_5_jd_skill_predictions.csv"
DEFAULT_REPORT = AI_ROOT / "reports" / "phase6_7_jd_skill_error_analysis.json"
DEFAULT_SCORED = AI_ROOT / "reports" / "phase6_7_jd_skill_error_analysis_scored.csv"


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise FileNotFoundError(f"CSV file not found: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def parse_skill_json(raw: str, field: str, record_id: str) -> list[str]:
    try:
        value = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{record_id}: {field} must contain a valid JSON array") from exc
    if not isinstance(value, list):
        raise ValueError(f"{record_id}: {field} must contain a JSON array")
    result: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{record_id}: {field} contains a blank or non-string skill")
        normalized = " ".join(item.split())
        key = normalized.casefold()
        if key not in seen:
            seen.add(key)
            result.append(normalized)
    return result


def keyed(skills: list[str]) -> dict[str, str]:
    return {" ".join(skill.split()).casefold(): skill for skill in skills}


def compare(gold: list[str], predicted: list[str]) -> dict[str, Any]:
    gold_map, pred_map = keyed(gold), keyed(predicted)
    tp_keys = gold_map.keys() & pred_map.keys()
    fp_keys = pred_map.keys() - gold_map.keys()
    fn_keys = gold_map.keys() - pred_map.keys()
    tp, fp, fn = len(tp_keys), len(fp_keys), len(fn_keys)
    precision = tp / (tp + fp) if tp + fp else (1.0 if fn == 0 else 0.0)
    recall = tp / (tp + fn) if tp + fn else (1.0 if fp == 0 else 0.0)
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "tp": tp, "fp": fp, "fn": fn,
        "precision": precision, "recall": recall, "f1": f1,
        "false_positive_skills": [pred_map[key] for key in sorted(fp_keys)],
        "false_negative_skills": [gold_map[key] for key in sorted(fn_keys)],
        "matched_skills": [gold_map[key] for key in sorted(tp_keys)],
    }


def load_approved(path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
    rows = read_csv(path)
    required = {
        "record_id", "title", "source", "human_reviewed_required_skills_json",
        "review_status", "reviewer_id_or_initials",
    }
    missing = required - set(rows[0].keys() if rows else [])
    if missing:
        raise ValueError(f"Annotation CSV missing columns: {sorted(missing)}")

    approved: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    statuses: Counter[str] = Counter()
    seen: set[str] = set()

    for line, row in enumerate(rows, start=2):
        rid = (row.get("record_id") or "").strip()
        status = (row.get("review_status") or "").strip().upper()
        statuses[status or "BLANK"] += 1
        if not rid:
            errors.append({"line": line, "error": "record_id is blank"})
            continue
        if rid in seen:
            errors.append({"line": line, "record_id": rid, "error": "duplicate record_id"})
            continue
        seen.add(rid)
        if status != "APPROVED":
            continue
        if not (row.get("reviewer_id_or_initials") or "").strip():
            errors.append({"line": line, "record_id": rid,
                           "error": "APPROVED row requires reviewer initials"})
            continue
        try:
            gold = parse_skill_json(
                row.get("human_reviewed_required_skills_json", ""),
                "human_reviewed_required_skills_json", rid,
            )
        except ValueError as exc:
            errors.append({"line": line, "record_id": rid, "error": str(exc)})
            continue
        approved.append({
            "record_id": rid,
            "title": (row.get("title") or "").strip(),
            "source": (row.get("source") or "").strip(),
            "reviewer": (row.get("reviewer_id_or_initials") or "").strip(),
            "gold": gold,
        })
    return approved, errors, dict(sorted(statuses.items()))


def load_predictions(path: Path) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    rows = read_csv(path)
    required = {"record_id", "predicted_required_skills_json"}
    missing = required - set(rows[0].keys() if rows else [])
    if missing:
        raise ValueError(f"Prediction CSV missing columns: {sorted(missing)}")
    predictions: dict[str, dict[str, Any]] = {}
    errors: list[dict[str, Any]] = []
    for line, row in enumerate(rows, start=2):
        rid = (row.get("record_id") or "").strip()
        if not rid:
            errors.append({"line": line, "error": "prediction record_id is blank"})
            continue
        if rid in predictions:
            errors.append({"line": line, "record_id": rid, "error": "duplicate prediction record_id"})
            continue
        try:
            skills = parse_skill_json(
                row.get("predicted_required_skills_json", ""),
                "predicted_required_skills_json", rid,
            )
        except ValueError as exc:
            errors.append({"line": line, "record_id": rid, "error": str(exc)})
            continue
        predictions[rid] = {
            "skills": skills,
            "model_name": (row.get("model_name") or "UNSPECIFIED").strip(),
            "model_version": (row.get("model_version") or "UNSPECIFIED").strip(),
        }
    return predictions, errors


def build_analysis(annotations_path: Path, predictions_path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    approved, annotation_errors, status_counts = load_approved(annotations_path)
    predictions, prediction_errors = load_predictions(predictions_path)
    eligible = [row for row in approved if row["record_id"] in predictions]

    scored: list[dict[str, Any]] = []
    totals = Counter()
    fp_frequency: Counter[str] = Counter()
    fn_frequency: Counter[str] = Counter()
    row_precisions: list[float] = []
    row_recalls: list[float] = []
    row_f1s: list[float] = []

    for row in eligible:
        pred = predictions[row["record_id"]]
        result = compare(row["gold"], pred["skills"])
        for key in ("tp", "fp", "fn"):
            totals[key] += result[key]
        fp_frequency.update(result["false_positive_skills"])
        fn_frequency.update(result["false_negative_skills"])
        row_precisions.append(result["precision"])
        row_recalls.append(result["recall"])
        row_f1s.append(result["f1"])
        scored.append({
            "record_id": row["record_id"],
            "title": row["title"],
            "source": row["source"],
            "reviewer": row["reviewer"],
            "human_required_skills_json": json.dumps(row["gold"], ensure_ascii=False),
            "predicted_required_skills_json": json.dumps(pred["skills"], ensure_ascii=False),
            "matched_skills_json": json.dumps(result["matched_skills"], ensure_ascii=False),
            "false_positive_skills_json": json.dumps(result["false_positive_skills"], ensure_ascii=False),
            "false_negative_skills_json": json.dumps(result["false_negative_skills"], ensure_ascii=False),
            "precision": round(result["precision"], 6),
            "recall": round(result["recall"], 6),
            "f1": round(result["f1"], 6),
            "model_name": pred["model_name"],
            "model_version": pred["model_version"],
        })

    tp, fp, fn = totals["tp"], totals["fp"], totals["fn"]
    micro_p = tp / (tp + fp) if tp + fp else (1.0 if fn == 0 and eligible else 0.0)
    micro_r = tp / (tp + fn) if tp + fn else (1.0 if fp == 0 and eligible else 0.0)
    micro_f1 = 2 * micro_p * micro_r / (micro_p + micro_r) if micro_p + micro_r else 0.0

    if not approved:
        status = "WAITING_FOR_HUMAN_ANNOTATIONS"
    elif not eligible:
        status = "NO_MATCHING_APPROVED_PREDICTIONS"
    elif annotation_errors or prediction_errors:
        status = "EVALUATED_WITH_INPUT_VALIDATION_ERRORS"
    else:
        status = "EVALUATED"

    report = {
        "report_name": "THRIVYA Phase 6.7 JD Skill Benchmark and Error Analysis",
        "phase": "6.7",
        "status": status,
        "scope": "Exact case-insensitive skill-name comparison against approved human annotations",
        "annotation_audit": {
            "total_rows": sum(status_counts.values()),
            "review_status_counts": status_counts,
            "approved_valid_rows": len(approved),
            "validation_errors": annotation_errors,
        },
        "prediction_audit": {
            "prediction_rows_valid": len(predictions),
            "validation_errors": prediction_errors,
        },
        "evaluation": {
            "approved_rows": len(approved),
            "rows_with_predictions": len(eligible),
            "prediction_coverage": round(len(eligible) / len(approved), 6) if approved else 0.0,
            "micro": {
                "true_positive": tp, "false_positive": fp, "false_negative": fn,
                "precision": round(micro_p, 6) if eligible else None,
                "recall": round(micro_r, 6) if eligible else None,
                "f1": round(micro_f1, 6) if eligible else None,
            },
            "macro": {
                "precision": round(mean(row_precisions), 6) if eligible else None,
                "recall": round(mean(row_recalls), 6) if eligible else None,
                "f1": round(mean(row_f1s), 6) if eligible else None,
            },
        },
        "error_analysis": {
            "most_common_false_positives": [
                {"skill": skill, "count": count}
                for skill, count in fp_frequency.most_common(25)
            ],
            "most_common_false_negatives": [
                {"skill": skill, "count": count}
                for skill, count in fn_frequency.most_common(25)
            ],
            "interpretation": (
                "False positives are predicted skills absent from the approved human list; "
                "false negatives are human-approved skills absent from the predictions. "
                "Review job-description context before changing taxonomy aliases or rules."
            ),
        },
        "model_provenance": {
            "model_names": sorted({p["model_name"] for p in predictions.values()}),
            "model_versions": sorted({p["model_version"] for p in predictions.values()}),
        },
        "safety": {
            "model_trained": False,
            "model_activated": False,
            "database_mutated": False,
            "taxonomy_mappings_changed": False,
            "human_labels_generated": False,
        },
        "next_step": (
            "Review false-positive and false-negative examples, document annotation policy, "
            "and create a held-out evaluation split before Phase 6.8 model training."
            if status == "EVALUATED"
            else "Complete and validate human annotations, then rerun this analysis."
        ),
    }
    return report, scored


def write_scored(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = [
        "record_id", "title", "source", "reviewer",
        "human_required_skills_json", "predicted_required_skills_json",
        "matched_skills_json", "false_positive_skills_json",
        "false_negative_skills_json", "precision", "recall", "f1",
        "model_name", "model_version",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annotations", type=Path, default=DEFAULT_ANNOTATIONS)
    parser.add_argument("--predictions", type=Path, default=DEFAULT_PREDICTIONS)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--scored-csv", type=Path, default=DEFAULT_SCORED)
    args = parser.parse_args()

    report, scored = build_analysis(args.annotations, args.predictions)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    write_scored(args.scored_csv, scored)

    evaluation = report["evaluation"]
    print("THRIVYA Phase 6.7 JD skill benchmark and error analysis")
    print(f"Approved human annotations: {evaluation['approved_rows']}")
    print(f"Rows with matching predictions: {evaluation['rows_with_predictions']}")
    print(f"Evaluation status: {report['status']}")
    if evaluation["micro"]["f1"] is not None:
        print(f"Micro precision: {evaluation['micro']['precision']}")
        print(f"Micro recall: {evaluation['micro']['recall']}")
        print(f"Micro F1: {evaluation['micro']['f1']}")
        print(f"Macro F1: {evaluation['macro']['f1']}")
    else:
        print("Metrics not calculated: approved human annotations are required.")
    print(f"Report written: {args.report.resolve()}")
    print(f"Scored CSV written: {args.scored_csv.resolve()}")
    print("No model was trained or activated; no database or taxonomy was modified.")
    return 2 if report["annotation_audit"]["validation_errors"] or report["prediction_audit"]["validation_errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
