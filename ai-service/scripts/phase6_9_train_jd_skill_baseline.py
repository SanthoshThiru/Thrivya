"""THRIVYA Phase 6.9: train an experimental JD skill multi-label baseline.

The model is trained on the Phase 6.8 weak/silver labels only. Metrics measure
agreement with those labels, not human-ground-truth extraction accuracy.

Run from ai-service:
    python scripts/phase6_9_train_jd_skill_baseline.py
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import joblib
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import (accuracy_score, f1_score, precision_score,
                             recall_score)
from sklearn.multiclass import OneVsRestClassifier
from sklearn.preprocessing import MultiLabelBinarizer
from sklearn.linear_model import SGDClassifier

AI_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = AI_ROOT / "data" / "processed" / "phase6_8_jd_skill_dataset_silver"
DEFAULT_ARTIFACT = AI_ROOT / "artifacts" / "phase6_9_jd_skill_baseline.joblib"
DEFAULT_REPORT = AI_ROOT / "reports" / "phase6_9_jd_skill_baseline_metrics.json"
DEFAULT_PREDICTIONS = AI_ROOT / "reports" / "phase6_9_jd_skill_test_predictions.csv"


def read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object: {path}")
    return value


def load_split(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(f"Required Phase 6.8 split not found: {path}")
    rows: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path.name}:{line_number}: invalid JSON: {exc}") from exc
            if not isinstance(row, dict):
                raise ValueError(f"{path.name}:{line_number}: record must be a JSON object")
            record_id = str(row.get("record_id", "")).strip()
            text = str(row.get("text", "")).strip()
            skills = row.get("skills")
            quality = str(row.get("label_quality", "")).strip().upper()
            if not record_id or not text:
                raise ValueError(f"{path.name}:{line_number}: record_id and text are required")
            if record_id in seen_ids:
                raise ValueError(f"{path.name}:{line_number}: duplicate record_id {record_id}")
            seen_ids.add(record_id)
            if quality != "WEAK_SILVER_LABEL":
                raise ValueError(
                    f"{path.name}:{line_number}: expected WEAK_SILVER_LABEL, got {quality or 'blank'}"
                )
            if not isinstance(skills, list) or not skills:
                raise ValueError(f"{path.name}:{line_number}: skills must be a non-empty array")
            cleaned: list[str] = []
            seen_skills: set[str] = set()
            for skill in skills:
                if not isinstance(skill, str) or not skill.strip():
                    raise ValueError(f"{path.name}:{line_number}: skill labels must be non-empty strings")
                label = " ".join(skill.split())
                if label.casefold() not in seen_skills:
                    seen_skills.add(label.casefold())
                    cleaned.append(label)
            if not cleaned:
                raise ValueError(f"{path.name}:{line_number}: no usable skill labels")
            row["record_id"] = record_id
            row["text"] = text
            row["skills"] = cleaned
            rows.append(row)
    if not rows:
        raise ValueError(f"Split is empty: {path}")
    return rows


def validate_manifest(manifest_path: Path) -> dict[str, Any]:
    manifest = read_json(manifest_path)
    label_type = str(manifest.get("label_type", "")).casefold()
    if "silver" not in label_type or "not human-verified" not in label_type:
        raise ValueError(
            "Phase 6.9 requires a Phase 6.8 manifest explicitly identifying weak/silver, "
            "NOT human-verified labels. Refusing to train on ambiguous provenance."
        )
    return manifest


def encode_labels(rows: list[dict[str, Any]], classes: list[str]) -> np.ndarray:
    class_index = {label: index for index, label in enumerate(classes)}
    matrix = np.zeros((len(rows), len(classes)), dtype=np.int8)
    for row_index, row in enumerate(rows):
        for label in row["skills"]:
            column = class_index.get(label)
            if column is not None:
                matrix[row_index, column] = 1
    return matrix


def choose_threshold(y_true: np.ndarray, probabilities: np.ndarray) -> tuple[float, dict[str, float]]:
    candidates = [0.20, 0.25, 0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.60]
    scored = []
    for threshold in candidates:
        predicted = (probabilities >= threshold).astype(np.int8)
        score = float(f1_score(y_true, predicted, average="micro", zero_division=0))
        scored.append((score, -abs(threshold - 0.5), threshold))
    _, _, selected = max(scored)
    return selected, {str(t): float(s) for s, _, t in scored}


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


def train_and_evaluate(
    data_dir: Path = DEFAULT_DATA_DIR,
    artifact_path: Path = DEFAULT_ARTIFACT,
    report_path: Path = DEFAULT_REPORT,
    predictions_path: Path = DEFAULT_PREDICTIONS,
    min_label_frequency: int = 60,
    max_features: int = 12000,
    overwrite: bool = False,
) -> dict[str, Any]:
    if min_label_frequency < 2:
        raise ValueError("min_label_frequency must be at least 2")
    if max_features < 100:
        raise ValueError("max_features must be at least 100")

    manifest_path = data_dir / "dataset_manifest.json"
    manifest = validate_manifest(manifest_path)
    train_rows = load_split(data_dir / "train.jsonl")
    validation_rows = load_split(data_dir / "validation.jsonl")
    test_rows = load_split(data_dir / "test.jsonl")

    train_ids = {r["record_id"] for r in train_rows}
    validation_ids = {r["record_id"] for r in validation_rows}
    test_ids = {r["record_id"] for r in test_rows}
    if train_ids & validation_ids or train_ids & test_ids or validation_ids & test_ids:
        raise ValueError("Record ID leakage detected across train/validation/test splits")

    frequency: Counter[str] = Counter()
    for row in train_rows:
        frequency.update(set(row["skills"]))
    classes = sorted(label for label, count in frequency.items() if count >= min_label_frequency)
    if len(classes) < 2:
        raise ValueError(
            f"Only {len(classes)} labels meet min_label_frequency={min_label_frequency}; "
            "at least two are required. Lower the threshold only if justified."
        )

    y_train = encode_labels(train_rows, classes)
    y_validation = encode_labels(validation_rows, classes)
    y_test = encode_labels(test_rows, classes)
    if np.any(y_train.sum(axis=0) == 0) or np.any(y_train.sum(axis=0) == len(train_rows)):
        raise ValueError("A retained label has no positive or no negative training examples")

    vectorizer = TfidfVectorizer(
        lowercase=True, strip_accents="unicode", ngram_range=(1, 2),
        min_df=2, max_features=max_features, sublinear_tf=True,
        token_pattern=r"(?u)\b\w[\w.+#-]*\b",
    )
    x_train = vectorizer.fit_transform([r["text"] for r in train_rows])
    x_validation = vectorizer.transform([r["text"] for r in validation_rows])
    x_test = vectorizer.transform([r["text"] for r in test_rows])

    classifier = OneVsRestClassifier(
        SGDClassifier(
            loss="log_loss", penalty="l2", alpha=1e-5, max_iter=100,
            tol=5e-2, class_weight="balanced", random_state=42,
        ),
        n_jobs=1,
    )
    classifier.fit(x_train, y_train)
    validation_probabilities = classifier.predict_proba(x_validation)
    threshold, threshold_scores = choose_threshold(y_validation, validation_probabilities)
    test_probabilities = classifier.predict_proba(x_test)
    y_pred = (test_probabilities >= threshold).astype(np.int8)
    metrics = metric_bundle(y_test, y_pred)

    total_test_mentions = sum(len(set(row["skills"])) for row in test_rows)
    retained_test_mentions = int(y_test.sum())
    coverage = retained_test_mentions / total_test_mentions if total_test_mentions else 0.0
    test_predictions: list[dict[str, Any]] = []
    for row, probabilities, truth in zip(test_rows, test_probabilities, y_test):
        predicted_indices = np.flatnonzero(probabilities >= threshold)
        predicted_labels = [classes[i] for i in predicted_indices]
        # If thresholding returns no label, retain the highest-scoring candidate for
        # a useful demo output; evaluation metrics remain based on the selected threshold.
        if not predicted_labels and len(probabilities):
            predicted_labels = [classes[int(np.argmax(probabilities))]]
        actual_labels = [classes[i] for i in np.flatnonzero(truth)]
        test_predictions.append({
            "record_id": row["record_id"],
            "title": row.get("title", ""),
            "source": row.get("source", ""),
            "silver_label_skills_in_model_vocabulary": actual_labels,
            "predicted_skills": predicted_labels,
            "label_quality": "WEAK_SILVER_LABEL",
        })

    outputs = [artifact_path, report_path, predictions_path]
    existing = [str(path) for path in outputs if path.exists()]
    if existing and not overwrite:
        raise FileExistsError(
            "Phase 6.9 output already exists: " + ", ".join(existing) +
            ". Back up outputs and rerun with --overwrite if replacement is intentional."
        )
    for path in outputs:
        path.parent.mkdir(parents=True, exist_ok=True)

    artifact = {
        "phase": "6.9",
        "model_name": "tfidf_ovr_logistic_regression_jd_skill_baseline",
        "vectorizer": vectorizer,
        "classifier": classifier,
        "classes": classes,
        "threshold": threshold,
        "label_type": "weak/silver; NOT human-verified ground truth",
        "training_manifest": manifest,
    }
    joblib.dump(artifact, artifact_path)
    with predictions_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=[
            "record_id", "title", "source", "silver_label_skills_in_model_vocabulary",
            "predicted_skills", "label_quality",
        ])
        writer.writeheader()
        for row in test_predictions:
            writer.writerow({
                **row,
                "silver_label_skills_in_model_vocabulary": json.dumps(row["silver_label_skills_in_model_vocabulary"], ensure_ascii=False),
                "predicted_skills": json.dumps(row["predicted_skills"], ensure_ascii=False),
            })

    report = {
        "phase": "6.9",
        "status": "EXPERIMENTAL_MODEL_TRAINED_AND_EVALUATED_ON_SILVER_LABELS",
        "model_name": artifact["model_name"],
        "algorithm": "TF-IDF word unigrams/bigrams + One-vs-Rest SGDClassifier (log-loss)",
        "label_type": "WEAK_SILVER_LABEL; NOT human-verified ground truth",
        "interpretation_warning": (
            "Metrics measure agreement with generated silver labels only. They are not "
            "human-ground-truth accuracy, hiring prediction quality, or production readiness."
        ),
        "split_counts": {
            "train": len(train_rows), "validation": len(validation_rows), "test": len(test_rows)
        },
        "training_label_count_before_frequency_filter": len(frequency),
        "retained_model_label_count": len(classes),
        "min_label_frequency": min_label_frequency,
        "excluded_rare_label_count": len(frequency) - len(classes),
        "test_label_coverage_in_model_vocabulary": coverage,
        "test_label_mentions_total": total_test_mentions,
        "test_label_mentions_retained": retained_test_mentions,
        "threshold_selected_on_validation_micro_f1": threshold,
        "validation_micro_f1_by_threshold": threshold_scores,
        "test_metrics_against_silver_labels": metrics,
        "outputs": {
            "model_artifact": str(artifact_path),
            "metrics_report": str(report_path),
            "test_predictions": str(predictions_path),
        },
        "deployment": {
            "activated": False,
            "database_modified": False,
            "taxonomy_modified": False,
            "requires_separate_review_and_model_registry_approval": True,
        },
    }
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--artifact", type=Path, default=DEFAULT_ARTIFACT)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--predictions", type=Path, default=DEFAULT_PREDICTIONS)
    parser.add_argument("--min-label-frequency", type=int, default=60)
    parser.add_argument("--max-features", type=int, default=12000)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = train_and_evaluate(
            data_dir=args.data_dir, artifact_path=args.artifact,
            report_path=args.report, predictions_path=args.predictions,
            min_label_frequency=args.min_label_frequency,
            max_features=args.max_features, overwrite=args.overwrite,
        )
    except (FileNotFoundError, FileExistsError, ValueError) as exc:
        print(f"PHASE 6.9 BLOCKED: {exc}", file=sys.stderr)
        return 2
    print("THRIVYA Phase 6.9 experimental JD skill baseline")
    print(f"Training rows: {report['split_counts']['train']}")
    print(f"Validation rows: {report['split_counts']['validation']}")
    print(f"Test rows: {report['split_counts']['test']}")
    print(f"Retained skill labels: {report['retained_model_label_count']}")
    print(f"Status: {report['status']}")
    print("Test metrics against silver labels:")
    for key, value in report["test_metrics_against_silver_labels"].items():
        print(f"  {key}: {value:.4f}")
    print(f"Model artifact: {report['outputs']['model_artifact']}")
    print(f"Metrics report: {report['outputs']['metrics_report']}")
    print(f"Test predictions: {report['outputs']['test_predictions']}")
    print("Not human-ground-truth metrics; model was not activated and database/taxonomy were not modified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
