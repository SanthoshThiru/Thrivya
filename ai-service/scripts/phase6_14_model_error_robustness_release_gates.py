from __future__ import annotations

"""Phase 6.14: error analysis, lightweight robustness checks, and release gates.

This phase evaluates the already-trained Phase 6.13 artifact. It does not train,
activate, register, or deploy a model. All labels remain weak-supervision labels.
"""

import argparse
import csv
import hashlib
import json
from pathlib import Path
from typing import Any

import joblib
import numpy as np
from sklearn.metrics import accuracy_score, f1_score, precision_score, recall_score

AI_DIR = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = AI_DIR / "data" / "processed" / "phase6_12_jd_skill_dataset_weak_supervision"
DEFAULT_QUALITY_REPORT = AI_DIR / "reports" / "phase6_12_weak_supervision_quality.json"
DEFAULT_ARTIFACT = AI_DIR / "artifacts" / "phase6_13_jd_skill_consensus_model.joblib"
DEFAULT_PHASE613_REPORT = AI_DIR / "reports" / "phase6_13_jd_skill_consensus_model_metrics.json"
DEFAULT_PREDICTIONS = AI_DIR / "reports" / "phase6_13_jd_skill_test_predictions.csv"
DEFAULT_REPORT = AI_DIR / "reports" / "phase6_14_model_error_robustness_release_gates.json"
DEFAULT_LABEL_CSV = AI_DIR / "reports" / "phase6_14_per_label_error_analysis.csv"
DEFAULT_RECORD_CSV = AI_DIR / "reports" / "phase6_14_per_record_error_analysis.csv"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_key(value: str) -> str:
    return " ".join(value.casefold().split())


def read_json(path: Path, description: str) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"{description} not found: {path}")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{description} must contain a JSON object")
    return value


def load_test_rows(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(f"Phase 6.12 test split not found: {path}")
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path.name}:{line_no}: invalid JSON") from exc
        record_id = str(item.get("record_id", "")).strip()
        text = str(item.get("text", "")).strip()
        skills = item.get("skills")
        quality = str(item.get("label_quality", "")).upper()
        if not record_id or not text or not isinstance(skills, list):
            raise ValueError(f"{path.name}:{line_no}: record_id, text and skills are required")
        if record_id in seen:
            raise ValueError(f"{path.name}:{line_no}: duplicate record_id {record_id}")
        if "WEAK_SUPERVISION" not in quality or "NOT_HUMAN_VERIFIED" not in quality:
            raise ValueError(f"{path.name}:{line_no}: unexpected label provenance")
        if any(not isinstance(skill, str) or not skill.strip() for skill in skills):
            raise ValueError(f"{path.name}:{line_no}: skills must contain non-empty strings")
        seen.add(record_id)
        rows.append({
            "record_id": record_id,
            "title": str(item.get("title", "")),
            "text": text,
            "skills": list(dict.fromkeys(skill.strip() for skill in skills)),
        })
    if not rows:
        raise ValueError("Phase 6.12 test split is empty")
    return rows


def parse_json_list(value: str, field: str, record_id: str) -> list[str]:
    try:
        result = json.loads(value)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{record_id}: invalid JSON in {field}") from exc
    if not isinstance(result, list) or any(not isinstance(x, str) for x in result):
        raise ValueError(f"{record_id}: {field} must be a JSON string array")
    return result


def metric_bundle(y_true: np.ndarray, y_pred: np.ndarray) -> dict[str, float]:
    return {
        "micro_precision": float(precision_score(y_true, y_pred, average="micro", zero_division=0)),
        "micro_recall": float(recall_score(y_true, y_pred, average="micro", zero_division=0)),
        "micro_f1": float(f1_score(y_true, y_pred, average="micro", zero_division=0)),
        "macro_precision": float(precision_score(y_true, y_pred, average="macro", zero_division=0)),
        "macro_recall": float(recall_score(y_true, y_pred, average="macro", zero_division=0)),
        "macro_f1": float(f1_score(y_true, y_pred, average="macro", zero_division=0)),
        "subset_accuracy": float(accuracy_score(y_true, y_pred)),
    }


def analyze(
    data_dir: Path = DEFAULT_DATA_DIR,
    quality_report_path: Path = DEFAULT_QUALITY_REPORT,
    artifact_path: Path = DEFAULT_ARTIFACT,
    phase613_report_path: Path = DEFAULT_PHASE613_REPORT,
    predictions_path: Path = DEFAULT_PREDICTIONS,
    report_path: Path = DEFAULT_REPORT,
    label_csv_path: Path = DEFAULT_LABEL_CSV,
    record_csv_path: Path = DEFAULT_RECORD_CSV,
    overwrite: bool = False,
) -> dict[str, Any]:
    outputs = [report_path, label_csv_path, record_csv_path]
    existing = [str(path) for path in outputs if path.exists()]
    if existing and not overwrite:
        raise FileExistsError(
            "Phase 6.14 outputs already exist: " + ", ".join(existing) +
            ". Back them up and rerun with --overwrite intentionally."
        )

    quality = read_json(quality_report_path, "Phase 6.12 quality report")
    if quality.get("status") != "AUTOMATED_WEAK_SUPERVISION_DATASET_GENERATED":
        raise ValueError("Phase 6.12 quality report status is not recognized")
    if "WEAK_SUPERVISION" not in str(quality.get("label_type", "")).upper():
        raise ValueError("Phase 6.12 label provenance is not weak supervision")

    prior = read_json(phase613_report_path, "Phase 6.13 metrics report")
    if prior.get("status") != "EXPERIMENTAL_MODEL_TRAINED_AND_COMPARED_ON_WEAK_SUPERVISION_LABELS":
        raise ValueError("Phase 6.13 report does not describe the expected experimental model")
    if "NOT HUMAN_VERIFIED" not in str(prior.get("label_type", "")).upper():
        raise ValueError("Phase 6.13 report does not preserve weak-label warning")
    if not artifact_path.is_file():
        raise FileNotFoundError(f"Phase 6.13 model artifact not found: {artifact_path}")

    artifact = joblib.load(artifact_path)
    required = ("vectorizer", "classifier", "classes", "threshold", "label_type")
    if any(key not in artifact for key in required):
        raise ValueError("Phase 6.13 artifact is missing required components")
    if "NOT HUMAN_VERIFIED" not in str(artifact["label_type"]).upper():
        raise ValueError("Model artifact does not identify weak-label provenance")
    classes = list(artifact["classes"])
    if not classes or len({canonical_key(x) for x in classes}) != len(classes):
        raise ValueError("Model artifact classes are empty or contain normalized duplicates")
    threshold = float(artifact["threshold"])
    if not 0.0 < threshold < 1.0:
        raise ValueError("Model threshold must be between zero and one")

    test_rows = load_test_rows(data_dir / "test.jsonl")
    with predictions_path.open("r", encoding="utf-8-sig", newline="") as handle:
        saved_rows = list(csv.DictReader(handle))
    saved_by_id: dict[str, dict[str, Any]] = {}
    for row in saved_rows:
        record_id = str(row.get("record_id", "")).strip()
        if not record_id or record_id in saved_by_id:
            raise ValueError("Phase 6.13 predictions contain a missing or duplicate record_id")
        saved_by_id[record_id] = row
    test_ids = [row["record_id"] for row in test_rows]
    if set(test_ids) != set(saved_by_id) or len(test_ids) != len(saved_by_id):
        raise ValueError("Phase 6.13 predictions do not align exactly with the Phase 6.12 test split")

    lookup = {canonical_key(label): idx for idx, label in enumerate(classes)}
    y_true = np.zeros((len(test_rows), len(classes)), dtype=np.int8)
    saved_predictions = np.zeros_like(y_true)
    for row_index, row in enumerate(test_rows):
        for skill in row["skills"]:
            idx = lookup.get(canonical_key(skill))
            if idx is not None:
                y_true[row_index, idx] = 1
        saved = saved_by_id[row["record_id"]]
        saved_labels = parse_json_list(
            saved.get("phase6_13_predicted_skills", ""), "phase6_13_predicted_skills", row["record_id"]
        )
        saved_truth = parse_json_list(
            saved.get("weak_consensus_labels_in_model_vocabulary", ""),
            "weak_consensus_labels_in_model_vocabulary", row["record_id"]
        )
        saved_set = {canonical_key(x) for x in saved_labels}
        truth_set = {canonical_key(x) for x in saved_truth}
        for idx, label in enumerate(classes):
            if canonical_key(label) in saved_set:
                saved_predictions[row_index, idx] = 1
            if bool(y_true[row_index, idx]) != (canonical_key(label) in truth_set):
                raise ValueError(f"{row['record_id']}: saved weak labels do not match test split")

    texts = [row["text"] for row in test_rows]
    probabilities = artifact["classifier"].predict_proba(artifact["vectorizer"].transform(texts))
    recomputed = (probabilities >= threshold).astype(np.int8)
    if not np.array_equal(recomputed, saved_predictions):
        raise ValueError("Saved Phase 6.13 predictions do not match the supplied model artifact and threshold")

    # Harmless formatting perturbations should not alter a lowercasing TF-IDF model.
    perturbed_texts = ["  " + " \n\t ".join(text.split()).swapcase() + "  " for text in texts]
    perturbed_probabilities = artifact["classifier"].predict_proba(
        artifact["vectorizer"].transform(perturbed_texts)
    )
    perturbed_predictions = (perturbed_probabilities >= threshold).astype(np.int8)
    robustness_equal = np.array_equal(recomputed, perturbed_predictions)
    robustness_changed = int(np.count_nonzero(np.any(recomputed != perturbed_predictions, axis=1)))

    metrics = metric_bundle(y_true, recomputed)
    label_rows: list[dict[str, Any]] = []
    for idx, label in enumerate(classes):
        truth = y_true[:, idx]
        pred = recomputed[:, idx]
        tp = int(np.logical_and(truth == 1, pred == 1).sum())
        fp = int(np.logical_and(truth == 0, pred == 1).sum())
        fn = int(np.logical_and(truth == 1, pred == 0).sum())
        support = int(truth.sum())
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        label_rows.append({
            "skill": label, "support": support, "predicted_count": int(pred.sum()),
            "true_positive": tp, "false_positive": fp, "false_negative": fn,
            "precision": round(precision, 6), "recall": round(recall, 6),
            "f1": round((2 * precision * recall / (precision + recall)) if precision + recall else 0.0, 6),
            "review_priority": "HIGH" if support >= 10 and (fp + fn) >= max(10, int(0.35 * support)) else "NORMAL",
        })
    label_rows.sort(key=lambda item: (item["review_priority"] != "HIGH", -(item["false_positive"] + item["false_negative"]), item["skill"].casefold()))

    record_rows: list[dict[str, Any]] = []
    for idx, row in enumerate(test_rows):
        truth_idx = set(np.flatnonzero(y_true[idx]).tolist())
        pred_idx = set(np.flatnonzero(recomputed[idx]).tolist())
        fp = [classes[j] for j in sorted(pred_idx - truth_idx)]
        fn = [classes[j] for j in sorted(truth_idx - pred_idx)]
        record_rows.append({
            "record_id": row["record_id"],
            "title": row["title"],
            "weak_label_count": len(truth_idx),
            "predicted_count": len(pred_idx),
            "false_positive_count": len(fp),
            "false_negative_count": len(fn),
            "false_positive_skills": json.dumps(fp, ensure_ascii=False),
            "false_negative_skills": json.dumps(fn, ensure_ascii=False),
            "error_status": "EXACT_MATCH" if not fp and not fn else ("OVER_PREDICTION" if fp and not fn else ("UNDER_PREDICTION" if fn and not fp else "MIXED_ERRORS")),
            "label_type": "WEAK_SUPERVISION_NOT_HUMAN_VERIFIED",
        })
    record_rows.sort(key=lambda item: (-(item["false_positive_count"] + item["false_negative_count"]), item["record_id"]))

    total_labels = int(y_true.sum())
    retained_labels = len(classes)
    coverage = float(prior.get("dataset", {}).get("test_label_coverage_in_model_vocabulary", 0.0))
    human_approved_count = int(quality.get("human_annotation_summary", {}).get("approved_count", 0))
    if human_approved_count == 0:
        # Phase 6.12 report schema may store annotation counts under different keys.
        human_approved_count = int(quality.get("approved_human_annotations", 0))

    gates = [
        {"gate": "phase6_13_artifact_and_prediction_integrity", "status": "PASS", "reason": "Artifact, test IDs, saved predictions and recomputed predictions align."},
        {"gate": "weak_label_provenance_disclosed", "status": "PASS", "reason": "All labels are explicitly marked as algorithmically generated weak supervision."},
        {"gate": "formatting_robustness", "status": "PASS" if robustness_equal else "FAIL", "reason": f"{robustness_changed} test records changed after case/whitespace-only perturbation."},
        {"gate": "test_label_vocabulary_coverage_at_least_95_percent", "status": "PASS" if coverage >= 0.95 else "BLOCKED", "reason": f"Observed coverage is {coverage:.2%}; required minimum is 95%."},
        {"gate": "independent_human_ground_truth_available", "status": "PASS" if human_approved_count > 0 else "BLOCKED", "reason": f"Approved human annotations reported: {human_approved_count}. Weak labels cannot substitute for independent ground truth."},
        {"gate": "production_activation", "status": "BLOCKED", "reason": "Phase 6.14 is an offline diagnostic only; human-ground-truth evaluation and separate registry approval are required."},
    ]
    blocked = [gate["gate"] for gate in gates if gate["status"] in ("BLOCKED", "FAIL")]
    status = "DIAGNOSTICS_COMPLETED_RELEASE_BLOCKED" if blocked else "DIAGNOSTICS_COMPLETED_RELEASE_REVIEW_REQUIRED"

    for path in outputs:
        path.parent.mkdir(parents=True, exist_ok=True)
    with label_csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(label_rows[0].keys()))
        writer.writeheader()
        writer.writerows(label_rows)
    with record_csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(record_rows[0].keys()))
        writer.writeheader()
        writer.writerows(record_rows)

    report = {
        "phase": "6.14",
        "status": status,
        "model_name": str(artifact.get("model_name", "phase6_13_consensus_model")),
        "label_type": "WEAK_SUPERVISION_CONSENSUS; NOT HUMAN_VERIFIED_GROUND_TRUTH",
        "interpretation_warning": "All error metrics compare model outputs with algorithmically generated weak labels, not independent human ground truth.",
        "inputs": {
            "artifact": str(artifact_path), "artifact_sha256": sha256_file(artifact_path),
            "phase6_13_report_sha256": sha256_file(phase613_report_path),
            "phase6_12_quality_report_sha256": sha256_file(quality_report_path),
            "test_records": len(test_rows), "model_labels": retained_labels,
            "threshold": threshold, "test_label_coverage": coverage,
            "test_weak_label_mentions_in_vocabulary": total_labels,
        },
        "metrics_against_weak_labels": metrics,
        "error_summary": {
            "exact_match_records": sum(row["error_status"] == "EXACT_MATCH" for row in record_rows),
            "over_prediction_records": sum(row["error_status"] == "OVER_PREDICTION" for row in record_rows),
            "under_prediction_records": sum(row["error_status"] == "UNDER_PREDICTION" for row in record_rows),
            "mixed_error_records": sum(row["error_status"] == "MIXED_ERRORS" for row in record_rows),
            "total_false_positives": int(sum(row["false_positive_count"] for row in record_rows)),
            "total_false_negatives": int(sum(row["false_negative_count"] for row in record_rows)),
            "high_priority_labels": sum(row["review_priority"] == "HIGH" for row in label_rows),
        },
        "robustness": {
            "test": "case_and_whitespace_invariance",
            "records_changed": robustness_changed,
            "all_predictions_unchanged": robustness_equal,
            "scope_warning": "This is a narrow formatting-invariance check, not semantic, adversarial, domain-shift or fairness validation.",
        },
        "release_gates": gates,
        "blocked_gates": blocked,
        "deployment": {"activated": False, "database_modified": False, "taxonomy_modified": False},
        "outputs": {"per_label_error_analysis": str(label_csv_path), "per_record_error_analysis": str(record_csv_path)},
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="THRIVYA Phase 6.14 model diagnostics and release gates")
    parser.add_argument("--overwrite", action="store_true", help="replace existing Phase 6.14 reports")
    args = parser.parse_args()
    result = analyze(overwrite=args.overwrite)
    print("THRIVYA Phase 6.14 model error analysis, robustness and release gates")
    print(f"Test records: {result['inputs']['test_records']}")
    print(f"Model labels: {result['inputs']['model_labels']}")
    print(f"Micro F1 against weak labels: {result['metrics_against_weak_labels']['micro_f1']:.4f}")
    print(f"Macro F1 against weak labels: {result['metrics_against_weak_labels']['macro_f1']:.4f}")
    print(f"Formatting-invariant predictions: {result['robustness']['all_predictions_unchanged']}")
    print(f"Status: {result['status']}")
    print("Blocked gates: " + (", ".join(result["blocked_gates"]) if result["blocked_gates"] else "none"))
    print(f"Report: {DEFAULT_REPORT}")
    print(f"Per-label errors: {DEFAULT_LABEL_CSV}")
    print(f"Per-record errors: {DEFAULT_RECORD_CSV}")
    print("No model was trained, activated, registered or deployed; no database/taxonomy was modified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
