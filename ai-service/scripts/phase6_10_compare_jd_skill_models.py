"""THRIVYA Phase 6.10: compare ESCO phrase matching with the Phase 6.9 model.

Both systems are evaluated on the exact same Phase 6.8 test records and against
the same silver-label vocabulary. Results are agreement with weak labels only.
Run from ai-service:
    python scripts/phase6_10_compare_jd_skill_models.py
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import joblib
import numpy as np
from sklearn.metrics import accuracy_score, f1_score, precision_score, recall_score

AI_ROOT = Path(__file__).resolve().parents[1]
if str(AI_ROOT) not in sys.path:
    sys.path.insert(0, str(AI_ROOT))
DEFAULT_DATA_DIR = AI_ROOT / "data" / "processed" / "phase6_8_jd_skill_dataset_silver"
DEFAULT_SUPERVISED = AI_ROOT / "reports" / "phase6_9_jd_skill_test_predictions.csv"
DEFAULT_ARTIFACT = AI_ROOT / "artifacts" / "phase6_9_jd_skill_baseline.joblib"
DEFAULT_ESCO = AI_ROOT / "data" / "processed" / "esco_skills.csv"
DEFAULT_REPORT = AI_ROOT / "reports" / "phase6_10_model_comparison.json"
DEFAULT_PER_LABEL = AI_ROOT / "reports" / "phase6_10_per_label_error_analysis.csv"
DEFAULT_PREDICTIONS = AI_ROOT / "reports" / "phase6_10_test_predictions_comparison.csv"


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(f"Required Phase 6.8 test split not found: {path}")
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    with path.open("r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path.name}:{line_no}: invalid JSON: {exc}") from exc
            if not isinstance(row, dict):
                raise ValueError(f"{path.name}:{line_no}: expected JSON object")
            rid = str(row.get("record_id", "")).strip()
            title = str(row.get("title", "")).strip()
            text = str(row.get("text", "")).strip()
            skills = row.get("skills")
            if not rid or not title or not text or not isinstance(skills, list):
                raise ValueError(f"{path.name}:{line_no}: missing record_id/title/text/skills")
            if rid in seen:
                raise ValueError(f"{path.name}:{line_no}: duplicate record_id {rid}")
            if str(row.get("label_quality", "")).upper() != "WEAK_SILVER_LABEL":
                raise ValueError(f"{path.name}:{line_no}: non-silver label provenance")
            seen.add(rid)
            rows.append(row)
    if not rows:
        raise ValueError(f"Phase 6.8 test split is empty: {path}")
    return rows


def read_supervised_predictions(path: Path) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(f"Phase 6.9 predictions not found: {path}")
    result: dict[str, dict[str, Any]] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"record_id", "silver_label_skills_in_model_vocabulary", "predicted_skills"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"Phase 6.9 prediction CSV missing columns: {sorted(missing)}")
        for line_no, row in enumerate(reader, 2):
            rid = (row.get("record_id") or "").strip()
            if not rid or rid in result:
                raise ValueError(f"Phase 6.9 prediction CSV line {line_no}: blank or duplicate record_id")
            try:
                truth = json.loads(row["silver_label_skills_in_model_vocabulary"])
                predicted = json.loads(row["predicted_skills"])
            except (TypeError, json.JSONDecodeError) as exc:
                raise ValueError(f"Phase 6.9 prediction CSV line {line_no}: invalid JSON array") from exc
            if not isinstance(truth, list) or not isinstance(predicted, list):
                raise ValueError(f"Phase 6.9 prediction CSV line {line_no}: expected arrays")
            result[rid] = {"truth": truth, "predicted": predicted}
    return result


def norm(value: str) -> str:
    return " ".join(str(value).casefold().split())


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


def compare_models(
    data_dir: Path = DEFAULT_DATA_DIR,
    supervised_path: Path = DEFAULT_SUPERVISED,
    artifact_path: Path = DEFAULT_ARTIFACT,
    report_path: Path = DEFAULT_REPORT,
    per_label_path: Path = DEFAULT_PER_LABEL,
    predictions_path: Path = DEFAULT_PREDICTIONS,
    esco_path: Path = DEFAULT_ESCO,
    overwrite: bool = False,
) -> dict[str, Any]:
    test_rows = read_jsonl(data_dir / "test.jsonl")
    supervised = read_supervised_predictions(supervised_path)
    if not artifact_path.is_file():
        raise FileNotFoundError(f"Phase 6.9 model artifact not found: {artifact_path}")
    artifact = joblib.load(artifact_path)
    if not isinstance(artifact, dict) or artifact.get("phase") != "6.9":
        raise ValueError("Phase 6.9 model artifact has unexpected metadata")
    if "silver" not in str(artifact.get("label_type", "")).casefold():
        raise ValueError("Phase 6.9 artifact does not declare silver-label provenance")
    required_artifact_fields = {"vectorizer", "classifier", "classes", "threshold"}
    if not required_artifact_fields.issubset(artifact):
        raise ValueError("Phase 6.9 artifact is missing vectorizer/classifier/classes/threshold")
    test_ids = {str(row["record_id"]) for row in test_rows}
    pred_ids = set(supervised)
    if test_ids != pred_ids:
        missing = sorted(test_ids - pred_ids)[:5]
        extra = sorted(pred_ids - test_ids)[:5]
        raise ValueError(
            f"Phase 6.9 predictions do not exactly match Phase 6.8 test IDs; missing={missing}, extra={extra}"
        )

    # The 43-label model vocabulary is defined by the Phase 6.9 silver-label
    # truth column. Use one shared vocabulary for both systems.
    normalized_vocabulary: dict[str, str] = {}
    for item in supervised.values():
        for label in item["truth"]:
            display = str(label).strip()
            if display:
                normalized_vocabulary.setdefault(norm(display), display)
    classes = sorted(normalized_vocabulary.values(), key=str.casefold)
    if len(classes) < 2:
        raise ValueError("Could not recover at least two retained Phase 6.9 labels")
    class_by_key = {norm(label): label for label in classes}
    model_classes = [str(label) for label in artifact["classes"]]
    model_class_keys = [norm(label) for label in model_classes]
    if set(model_class_keys) != set(class_by_key):
        raise ValueError("Phase 6.9 artifact classes do not match the retained silver-label vocabulary")
    threshold = float(artifact["threshold"])
    probabilities = artifact["classifier"].predict_proba(
        artifact["vectorizer"].transform([str(row["text"]) for row in test_rows])
    )
    if probabilities.shape != (len(test_rows), len(model_classes)):
        raise ValueError("Phase 6.9 artifact returned unexpected prediction dimensions")
    phrase_lookup = build_esco_phrase_lookup(classes, esco_path)
    n = len(test_rows)
    y_true = np.zeros((n, len(classes)), dtype=np.int8)
    y_supervised = np.zeros_like(y_true)
    y_esco = np.zeros_like(y_true)
    index = {label: i for i, label in enumerate(classes)}
    per_record: list[dict[str, Any]] = []

    for row_i, row in enumerate(test_rows):
        rid = str(row["record_id"])
        pred_row = supervised[rid]
        truth = {class_by_key[norm(x)] for x in pred_row["truth"] if norm(x) in class_by_key}
        model_labels = {class_by_key[model_class_keys[col]] for col, score in enumerate(probabilities[row_i]) if float(score) >= threshold}
        for label in truth:
            y_true[row_i, index[label]] = 1
        for label in model_labels:
            y_supervised[row_i, index[label]] = 1

        # Apply the same conservative exact phrase/alias principle as the ESCO
        # service, restricted to the shared model vocabulary for fair scoring.
        mapped_esco = match_esco_phrases(str(row.get("title", "")) + "\n" + str(row["text"]), phrase_lookup)
        for label in mapped_esco:
            y_esco[row_i, index[label]] = 1
        per_record.append({
            "record_id": rid,
            "title": row.get("title", ""),
            "silver_labels_in_shared_vocabulary": sorted(truth, key=str.casefold),
            "esco_exact_phrase_predictions": sorted(mapped_esco, key=str.casefold),
            "supervised_predictions": sorted(model_labels, key=str.casefold),
            "label_quality": "WEAK_SILVER_LABEL",
        })

    esco_metrics = metric_bundle(y_true, y_esco)
    supervised_metrics = metric_bundle(y_true, y_supervised)
    per_label: list[dict[str, Any]] = []
    for label_i, label in enumerate(classes):
        truth = y_true[:, label_i]
        esco_pred = y_esco[:, label_i]
        ml_pred = y_supervised[:, label_i]
        support = int(truth.sum())
        per_label.append({
            "skill": label,
            "silver_support": support,
            "esco_precision": float(precision_score(truth, esco_pred, zero_division=0)),
            "esco_recall": float(recall_score(truth, esco_pred, zero_division=0)),
            "esco_f1": float(f1_score(truth, esco_pred, zero_division=0)),
            "esco_false_positives": int(((esco_pred == 1) & (truth == 0)).sum()),
            "esco_false_negatives": int(((esco_pred == 0) & (truth == 1)).sum()),
            "supervised_precision": float(precision_score(truth, ml_pred, zero_division=0)),
            "supervised_recall": float(recall_score(truth, ml_pred, zero_division=0)),
            "supervised_f1": float(f1_score(truth, ml_pred, zero_division=0)),
            "supervised_false_positives": int(((ml_pred == 1) & (truth == 0)).sum()),
            "supervised_false_negatives": int(((ml_pred == 0) & (truth == 1)).sum()),
        })

    outputs = [report_path, per_label_path, predictions_path]
    existing = [str(path) for path in outputs if path.exists()]
    if existing and not overwrite:
        raise FileExistsError("Phase 6.10 output already exists: " + ", ".join(existing) + ". Use --overwrite only intentionally.")
    for path in outputs:
        path.parent.mkdir(parents=True, exist_ok=True)

    with per_label_path.open("w", encoding="utf-8-sig", newline="") as handle:
        fields = list(per_label[0].keys())
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader(); writer.writerows(per_label)
    with predictions_path.open("w", encoding="utf-8-sig", newline="") as handle:
        fields = list(per_record[0].keys())
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for item in per_record:
            writer.writerow({k: json.dumps(v, ensure_ascii=False) if isinstance(v, list) else v for k, v in item.items()})

    report = {
        "phase": "6.10",
        "status": "COMPARISON_COMPLETED_ON_SHARED_SILVER_TEST_SET",
        "evaluation_basis": "weak/silver labels; NOT human-verified ground truth",
        "interpretation_warning": (
            "This comparison measures agreement with generated silver labels only. It does not establish "
            "human-ground-truth extraction accuracy, hiring prediction quality, or production readiness."
        ),
        "test_record_count": n,
        "shared_skill_vocabulary_count": len(classes),
        "shared_skill_vocabulary": classes,
        "phase6_9_model_artifact": str(artifact_path),
        "phase6_9_threshold": threshold,
        "comparison_design": {
            "same_test_records": True,
            "same_silver_label_targets": True,
            "same_skill_vocabulary": True,
            "esco_baseline": "Existing deterministic ESCO canonical-label/alias phrase extractor rerun on the Phase 6.8 test descriptions; exact alias-to-source-label mapping only.",
            "supervised_model": "Phase 6.9 TF-IDF + One-vs-Rest SGDClassifier; predictions recomputed from the saved artifact using its validation-selected threshold (without demo fallback labels).",
            "out_of_vocabulary_esco_candidates_excluded": True,
            "label_case_normalization": "Case-insensitive exact label normalization is used for the shared comparison vocabulary to avoid duplicate labels that differ only by capitalization.",
        },
        "metrics_against_silver_labels": {
            "esco_exact_phrase_baseline": esco_metrics,
            "phase6_9_supervised_model": supervised_metrics,
            "supervised_minus_esco": {key: supervised_metrics[key] - esco_metrics[key] for key in esco_metrics},
        },
        "per_label_error_analysis": str(per_label_path),
        "test_predictions_comparison": str(predictions_path),
        "deployment": {"activated": False, "database_modified": False, "taxonomy_modified": False},
    }
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


def normalize_phrase(value: str) -> str:
    return re.sub(r"[^a-z0-9+#.]+", " ", value.casefold()).strip()


def build_esco_phrase_lookup(classes: list[str], esco_path: Path = DEFAULT_ESCO) -> dict[str, set[str]]:
    """Build exact ESCO canonical/alias phrases mapped to shared source labels."""
    if not esco_path.is_file():
        raise FileNotFoundError(f"ESCO skill catalogue not found: {esco_path}")
    class_keys = {norm(label): label for label in classes}
    lookup: dict[str, set[str]] = defaultdict(set)
    with esco_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"canonical_label", "aliases"}
        if not required.issubset(set(reader.fieldnames or [])):
            raise ValueError("ESCO catalogue missing canonical_label or aliases columns")
        for row in reader:
            canonical = (row.get("canonical_label") or "").strip()
            if not canonical:
                continue
            variants = [canonical] + [a.strip() for a in (row.get("aliases") or "").split("|") if a.strip()]
            matched_classes: set[str] = set()
            for variant in variants:
                source_label = class_keys.get(norm(variant))
                if source_label:
                    matched_classes.add(source_label)
            if not matched_classes:
                continue
            # Any canonical or alias phrase for this ESCO concept maps to the
            # source label(s) that exactly matched one of its variants.
            for variant in variants:
                phrase = normalize_phrase(variant)
                if phrase and len(phrase) >= 3:
                    lookup[phrase].update(matched_classes)
    return dict(lookup)


def match_esco_phrases(text: str, phrase_lookup: dict[str, set[str]]) -> set[str]:
    normalized_text = normalize_phrase(text)
    padded = f" {normalized_text} "
    matched: set[str] = set()
    for phrase, labels in phrase_lookup.items():
        if f" {phrase} " in padded:
            matched.update(labels)
    return matched


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--supervised", type=Path, default=DEFAULT_SUPERVISED)
    parser.add_argument("--artifact", type=Path, default=DEFAULT_ARTIFACT)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--per-label", type=Path, default=DEFAULT_PER_LABEL)
    parser.add_argument("--predictions", type=Path, default=DEFAULT_PREDICTIONS)
    parser.add_argument("--esco", type=Path, default=DEFAULT_ESCO)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = compare_models(args.data_dir, args.supervised, args.artifact, args.report, args.per_label, args.predictions, args.esco, args.overwrite)
    except (FileNotFoundError, FileExistsError, ValueError, KeyError) as exc:
        print(f"PHASE 6.10 BLOCKED: {exc}", file=sys.stderr)
        return 2
    print("THRIVYA Phase 6.10 model comparison and error analysis")
    print(f"Test records: {report['test_record_count']}")
    print(f"Shared skill labels: {report['shared_skill_vocabulary_count']}")
    print(f"Status: {report['status']}")
    for model, metrics in report["metrics_against_silver_labels"].items():
        if model == "supervised_minus_esco":
            continue
        print(f"{model}:")
        for key, value in metrics.items():
            print(f"  {key}: {value:.4f}")
    print(f"Report: {args.report.resolve()}")
    print(f"Per-label error analysis: {args.per_label.resolve()}")
    print(f"Prediction comparison: {args.predictions.resolve()}")
    print("Metrics measure silver-label agreement only; no model activated and no database/taxonomy modified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
