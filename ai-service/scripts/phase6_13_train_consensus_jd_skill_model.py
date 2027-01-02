from __future__ import annotations

"""Phase 6.13: train and compare a JD skill model on Phase 6.12 weak labels.

All labels remain algorithmically generated weak supervision. This script does
not claim human-ground-truth accuracy and does not activate a production model.
"""

import argparse
import csv
import hashlib
import json
import sys
import warnings
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import joblib
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import SGDClassifier
from sklearn.multiclass import OneVsRestClassifier
from sklearn.metrics import (
    accuracy_score,
    f1_score,
    precision_score,
    recall_score,
)

AI_DIR = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = AI_DIR / "data" / "processed" / "phase6_12_jd_skill_dataset_weak_supervision"
DEFAULT_QUALITY_REPORT = AI_DIR / "reports" / "phase6_12_weak_supervision_quality.json"
DEFAULT_OLD_ARTIFACT = AI_DIR / "artifacts" / "phase6_9_jd_skill_baseline.joblib"
DEFAULT_ARTIFACT = AI_DIR / "artifacts" / "phase6_13_jd_skill_consensus_model.joblib"
DEFAULT_REPORT = AI_DIR / "reports" / "phase6_13_jd_skill_consensus_model_metrics.json"
DEFAULT_PREDICTIONS = AI_DIR / "reports" / "phase6_13_jd_skill_test_predictions.csv"
DEFAULT_COMPARISON = AI_DIR / "reports" / "phase6_13_model_comparison.csv"
THRESHOLDS = tuple(round(x, 2) for x in np.arange(0.20, 0.651, 0.05))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_key(value: str) -> str:
    return " ".join(value.casefold().split())


def validate_quality_report(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Phase 6.12 quality report not found: {path}")
    report = json.loads(path.read_text(encoding="utf-8"))
    if report.get("status") != "AUTOMATED_WEAK_SUPERVISION_DATASET_GENERATED":
        raise ValueError("Phase 6.12 report does not confirm successful weak-supervision generation")
    label_type = str(report.get("label_type", "")).upper()
    if "WEAK_SUPERVISION" not in label_type or "NOT HUMAN_VERIFIED" not in label_type:
        raise ValueError("Phase 6.12 report must explicitly identify non-human-verified weak labels")
    return report


def load_split(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(f"Required Phase 6.12 split missing: {path}")
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path.name}:{line_no}: invalid JSON") from exc
        record_id = str(row.get("record_id", "")).strip()
        text = str(row.get("text", "")).strip()
        skills = row.get("skills")
        quality = str(row.get("label_quality", "")).upper()
        if not record_id or not text:
            raise ValueError(f"{path.name}:{line_no}: record_id and text are required")
        if record_id in seen:
            raise ValueError(f"{path.name}:{line_no}: duplicate record_id {record_id}")
        if not isinstance(skills, list) or any(not isinstance(x, str) or not x.strip() for x in skills):
            raise ValueError(f"{path.name}:{line_no}: skills must be a non-empty-string array (empty array allowed)")
        if "WEAK_SUPERVISION" not in quality or "NOT_HUMAN_VERIFIED" not in quality:
            raise ValueError(f"{path.name}:{line_no}: unexpected label provenance {quality!r}")
        seen.add(record_id)
        rows.append({
            "record_id": record_id,
            "title": str(row.get("title", "")),
            "source": str(row.get("source", "")),
            "text": text,
            "skills": list(dict.fromkeys(x.strip() for x in skills)),
        })
    if not rows:
        raise ValueError(f"Split is empty: {path}")
    return rows


def choose_canonical_labels(train_rows: list[dict[str, Any]], min_label_frequency: int) -> tuple[list[str], Counter[str]]:
    counts: Counter[str] = Counter()
    spellings: dict[str, Counter[str]] = defaultdict(Counter)
    for row in train_rows:
        per_record: dict[str, list[str]] = defaultdict(list)
        for label in set(row["skills"]):
            per_record[canonical_key(label)].append(label)
        for key, variants in per_record.items():
            counts[key] += 1
            # Count one deterministic spelling per record so case-only duplicates
            # cannot inflate label frequency.
            chosen = sorted(variants, key=lambda value: (value.casefold(), value))[0]
            spellings[key][chosen] += 1
    retained = [key for key, count in counts.items() if count >= min_label_frequency]
    retained.sort(key=lambda key: key)
    classes = [
        sorted(spellings[key].items(), key=lambda item: (-item[1], item[0].casefold(), item[0]))[0][0]
        for key in retained
    ]
    if len(classes) < 2:
        raise ValueError(
            f"Only {len(classes)} case-normalized labels meet min_label_frequency={min_label_frequency}; "
            "at least two are required."
        )
    return classes, counts


def encode_labels(rows: list[dict[str, Any]], classes: list[str]) -> np.ndarray:
    lookup = {canonical_key(label): index for index, label in enumerate(classes)}
    matrix = np.zeros((len(rows), len(classes)), dtype=np.int8)
    for row_index, row in enumerate(rows):
        for label in set(row["skills"]):
            index = lookup.get(canonical_key(label))
            if index is not None:
                matrix[row_index, index] = 1
    return matrix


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


def select_threshold(y_true: np.ndarray, probabilities: np.ndarray) -> tuple[float, dict[str, float]]:
    scores = {
        f"{threshold:.2f}": float(
            f1_score(y_true, (probabilities >= threshold).astype(np.int8), average="micro", zero_division=0)
        )
        for threshold in THRESHOLDS
    }
    best = max(THRESHOLDS, key=lambda threshold: (scores[f"{threshold:.2f}"], -abs(threshold - 0.40)))
    return best, scores


def align_old_model(
    artifact_path: Path,
    test_rows: list[dict[str, Any]],
    shared_classes: list[str],
) -> tuple[np.ndarray, dict[str, Any]]:
    if not artifact_path.is_file():
        raise FileNotFoundError(f"Phase 6.9 baseline artifact not found: {artifact_path}")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        old = joblib.load(artifact_path)
    if not all(key in old for key in ("vectorizer", "classifier", "classes", "threshold")):
        raise ValueError("Phase 6.9 artifact is missing required model components")
    old_probabilities = old["classifier"].predict_proba(
        old["vectorizer"].transform([row["text"] for row in test_rows])
    )
    old_classes = list(old["classes"])
    target_index = {canonical_key(label): index for index, label in enumerate(shared_classes)}
    aligned = np.zeros((len(test_rows), len(shared_classes)), dtype=float)
    for old_index, old_label in enumerate(old_classes):
        new_index = target_index.get(canonical_key(str(old_label)))
        if new_index is not None:
            # Collapse case-only duplicate classes by taking the strongest probability.
            aligned[:, new_index] = np.maximum(aligned[:, new_index], old_probabilities[:, old_index])
    old_keys = {canonical_key(str(label)) for label in old_classes}
    new_keys = {canonical_key(label) for label in shared_classes}
    details = {
        "artifact": str(artifact_path),
        "artifact_sha256": sha256_file(artifact_path),
        "original_class_count": len(old_classes),
        "new_model_class_count": len(shared_classes),
        "case_normalized_shared_class_count": len(old_keys & new_keys),
        "threshold": float(old["threshold"]),
        "compatibility_warnings": [str(item.message) for item in caught],
    }
    return aligned, details


def train_and_evaluate(
    data_dir: Path = DEFAULT_DATA_DIR,
    quality_report_path: Path = DEFAULT_QUALITY_REPORT,
    old_artifact_path: Path = DEFAULT_OLD_ARTIFACT,
    artifact_path: Path = DEFAULT_ARTIFACT,
    report_path: Path = DEFAULT_REPORT,
    predictions_path: Path = DEFAULT_PREDICTIONS,
    comparison_path: Path = DEFAULT_COMPARISON,
    min_label_frequency: int = 60,
    max_features: int = 12000,
    overwrite: bool = False,
) -> dict[str, Any]:
    if min_label_frequency < 2:
        raise ValueError("min_label_frequency must be at least 2")
    if max_features < 100:
        raise ValueError("max_features must be at least 100")
    quality_report = validate_quality_report(quality_report_path)
    train_rows = load_split(data_dir / "train.jsonl")
    validation_rows = load_split(data_dir / "validation.jsonl")
    test_rows = load_split(data_dir / "test.jsonl")
    all_ids: set[str] = set()
    for split_name, rows in (("train", train_rows), ("validation", validation_rows), ("test", test_rows)):
        for row in rows:
            if row["record_id"] in all_ids:
                raise ValueError(f"Duplicate record_id across Phase 6.12 splits: {row['record_id']}")
            all_ids.add(row["record_id"])
    expected = quality_report.get("split_counts", {})
    for split_name, rows in (("train", train_rows), ("validation", validation_rows), ("test", test_rows)):
        if split_name in expected and int(expected[split_name].get("record_count", -1)) != len(rows):
            raise ValueError(f"{split_name} row count does not match Phase 6.12 quality report")

    classes, raw_frequency = choose_canonical_labels(train_rows, min_label_frequency)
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
    threshold, threshold_scores = select_threshold(y_validation, validation_probabilities)
    new_probabilities = classifier.predict_proba(x_test)
    new_predictions = (new_probabilities >= threshold).astype(np.int8)

    old_probabilities, old_details = align_old_model(old_artifact_path, test_rows, classes)
    old_threshold = old_details["threshold"]
    old_predictions = (old_probabilities >= old_threshold).astype(np.int8)
    shared_label_count = int(old_details["case_normalized_shared_class_count"])
    if shared_label_count == 0:
        raise ValueError("Phase 6.9 and Phase 6.13 models have no shared labels to compare")

    metrics_new = metric_bundle(y_test, new_predictions)
    metrics_old = metric_bundle(y_test, old_predictions)
    test_label_mentions = int(sum(len({canonical_key(x) for x in row["skills"]}) for row in test_rows))
    retained_test_mentions = int(y_test.sum())
    coverage = retained_test_mentions / test_label_mentions if test_label_mentions else 0.0

    outputs = [artifact_path, report_path, predictions_path, comparison_path]
    existing = [str(path) for path in outputs if path.exists()]
    if existing and not overwrite:
        raise FileExistsError(
            "Phase 6.13 outputs already exist: " + ", ".join(existing) +
            ". Back up outputs and rerun with --overwrite intentionally."
        )
    for path in outputs:
        path.parent.mkdir(parents=True, exist_ok=True)

    artifact = {
        "phase": "6.13",
        "model_name": "tfidf_ovr_sgd_jd_skill_consensus_model",
        "vectorizer": vectorizer,
        "classifier": classifier,
        "classes": classes,
        "threshold": threshold,
        "label_type": "WEAK_SUPERVISION_CONSENSUS; NOT HUMAN_VERIFIED_GROUND_TRUTH",
        "training_data_manifest_sha256": sha256_file(quality_report_path),
        "algorithm": "TF-IDF word unigrams/bigrams + One-vs-Rest SGDClassifier (log-loss)",
    }
    joblib.dump(artifact, artifact_path)

    per_record = []
    for idx, row in enumerate(test_rows):
        per_record.append({
            "record_id": row["record_id"],
            "title": row["title"],
            "weak_consensus_labels_in_model_vocabulary": [
                classes[j] for j in np.flatnonzero(y_test[idx])
            ],
            "phase6_13_predicted_skills": [
                classes[j] for j in np.flatnonzero(new_predictions[idx])
            ],
            "phase6_9_predicted_skills_shared_vocabulary": [
                classes[j] for j in np.flatnonzero(old_predictions[idx])
            ],
            "label_quality": "WEAK_SUPERVISION_CONSENSUS_NOT_HUMAN_VERIFIED",
        })
    with predictions_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(per_record[0].keys()))
        writer.writeheader()
        for row in per_record:
            writer.writerow({
                key: json.dumps(value, ensure_ascii=False) if isinstance(value, list) else value
                for key, value in row.items()
            })

    comparison_rows = []
    for idx, label in enumerate(classes):
        truth = y_test[:, idx]
        old_pred = old_predictions[:, idx]
        new_pred = new_predictions[:, idx]
        comparison_rows.append({
            "skill": label,
            "test_support": int(truth.sum()),
            "phase6_9_true_positive": int(np.logical_and(truth == 1, old_pred == 1).sum()),
            "phase6_9_false_positive": int(np.logical_and(truth == 0, old_pred == 1).sum()),
            "phase6_9_false_negative": int(np.logical_and(truth == 1, old_pred == 0).sum()),
            "phase6_13_true_positive": int(np.logical_and(truth == 1, new_pred == 1).sum()),
            "phase6_13_false_positive": int(np.logical_and(truth == 0, new_pred == 1).sum()),
            "phase6_13_false_negative": int(np.logical_and(truth == 1, new_pred == 0).sum()),
        })
    with comparison_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(comparison_rows[0].keys()))
        writer.writeheader()
        writer.writerows(comparison_rows)

    report = {
        "phase": "6.13",
        "status": "EXPERIMENTAL_MODEL_TRAINED_AND_COMPARED_ON_WEAK_SUPERVISION_LABELS",
        "model_name": artifact["model_name"],
        "algorithm": artifact["algorithm"],
        "label_type": artifact["label_type"],
        "interpretation_warning": (
            "All reported metrics measure agreement with Phase 6.12 algorithmically generated weak-supervision "
            "labels. They are not human-ground-truth accuracy, hiring prediction quality, or production readiness."
        ),
        "dataset": {
            "source_phase": "6.12",
            "quality_report": str(quality_report_path),
            "quality_report_sha256": sha256_file(quality_report_path),
            "split_counts": {
                "train": len(train_rows), "validation": len(validation_rows), "test": len(test_rows)
            },
            "case_normalized_label_count_before_frequency_filter": len(raw_frequency),
            "retained_model_label_count": len(classes),
            "min_label_frequency": min_label_frequency,
            "test_label_coverage_in_model_vocabulary": coverage,
            "test_label_mentions_total_case_normalized": test_label_mentions,
            "test_label_mentions_retained": retained_test_mentions,
        },
        "threshold_selected_on_validation_micro_f1": threshold,
        "validation_micro_f1_by_threshold": threshold_scores,
        "phase6_13_test_metrics_against_weak_consensus_labels": metrics_new,
        "phase6_9_baseline_test_metrics_against_same_weak_consensus_labels": metrics_old,
        "comparison": {
            "test_records_shared": len(test_rows),
            "case_normalized_shared_label_count": shared_label_count,
            "phase6_9_artifact": old_details,
            "phase6_9_threshold": old_threshold,
            "comparison_scope": "Both models evaluated on identical Phase 6.12 test records and the shared label vocabulary.",
        },
        "outputs": {
            "model_artifact": str(artifact_path),
            "metrics_report": str(report_path),
            "test_predictions": str(predictions_path),
            "per_label_comparison": str(comparison_path),
        },
        "deployment": {
            "activated": False,
            "database_modified": False,
            "taxonomy_modified": False,
            "requires_separate_evaluation_and_model_registry_approval": True,
        },
    }
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--quality-report", type=Path, default=DEFAULT_QUALITY_REPORT)
    parser.add_argument("--old-artifact", type=Path, default=DEFAULT_OLD_ARTIFACT)
    parser.add_argument("--artifact", type=Path, default=DEFAULT_ARTIFACT)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--predictions", type=Path, default=DEFAULT_PREDICTIONS)
    parser.add_argument("--comparison", type=Path, default=DEFAULT_COMPARISON)
    parser.add_argument("--min-label-frequency", type=int, default=60)
    parser.add_argument("--max-features", type=int, default=12000)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = train_and_evaluate(
            data_dir=args.data_dir,
            quality_report_path=args.quality_report,
            old_artifact_path=args.old_artifact,
            artifact_path=args.artifact,
            report_path=args.report,
            predictions_path=args.predictions,
            comparison_path=args.comparison,
            min_label_frequency=args.min_label_frequency,
            max_features=args.max_features,
            overwrite=args.overwrite,
        )
    except (FileNotFoundError, FileExistsError, ValueError, KeyError) as exc:
        print(f"PHASE 6.13 BLOCKED: {exc}", file=sys.stderr)
        return 2
    print("THRIVYA Phase 6.13 experimental training on multi-source weak-supervision labels")
    print(f"Train/validation/test: {report['dataset']['split_counts']}")
    print(f"Retained case-normalized labels: {report['dataset']['retained_model_label_count']}")
    print(f"Test label coverage in model vocabulary: {report['dataset']['test_label_coverage_in_model_vocabulary']:.2%}")
    print(f"Status: {report['status']}")
    print("Phase 6.13 test metrics against weak consensus labels:")
    for key, value in report["phase6_13_test_metrics_against_weak_consensus_labels"].items():
        print(f"  {key}: {value:.4f}")
    print("Phase 6.9 baseline on same test records/shared labels:")
    for key, value in report["phase6_9_baseline_test_metrics_against_same_weak_consensus_labels"].items():
        print(f"  {key}: {value:.4f}")
    print(f"Model artifact: {report['outputs']['model_artifact']}")
    print(f"Metrics report: {report['outputs']['metrics_report']}")
    print(f"Predictions: {report['outputs']['test_predictions']}")
    print(f"Per-label comparison: {report['outputs']['per_label_comparison']}")
    compatibility = report["comparison"]["phase6_9_artifact"]["compatibility_warnings"]
    if compatibility:
        print(f"WARNING: Phase 6.9 artifact emitted {len(compatibility)} compatibility warning(s); inspect the JSON report before relying on baseline comparison.")
    print("Metrics are weak-label agreement only; no model activated and no database/taxonomy modified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
