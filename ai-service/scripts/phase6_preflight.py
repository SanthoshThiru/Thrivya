"""
Read-only Phase 6 preflight for THRIVYA.

Audits local dataset files and existing baseline metadata. It does not connect
to PostgreSQL, mutate project data, train models, or activate model versions.
Run from any working directory:
    python scripts/phase6_preflight.py
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any


AI_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = AI_ROOT.parent


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_text(value: Any) -> str:
    return " ".join(str(value or "").split()).casefold()


def read_csv(path: Path) -> tuple[list[dict[str, str]], list[str]]:
    if not path.exists():
        return [], []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader), list(reader.fieldnames or [])


def csv_audit(
    relative_path: str,
    required_columns: tuple[str, ...] = (),
    unique_column: str | None = None,
    text_column: str | None = None,
) -> dict[str, Any]:
    path = AI_ROOT / relative_path
    if not path.exists():
        return {
            "path": relative_path,
            "exists": False,
            "status": "MISSING",
            "rows": 0,
            "columns": [],
            "missing_required_columns": list(required_columns),
        }

    rows, columns = read_csv(path)
    missing = [column for column in required_columns if column not in columns]
    result: dict[str, Any] = {
        "path": relative_path,
        "exists": True,
        "status": "PASS" if not missing else "FAIL",
        "rows": len(rows),
        "columns": columns,
        "missing_required_columns": missing,
        "sha256": sha256_file(path),
    }

    if unique_column and unique_column in columns:
        values = [normalize_text(row.get(unique_column)) for row in rows]
        values = [value for value in values if value]
        result["duplicate_" + unique_column] = len(values) - len(set(values))

    if text_column and text_column in columns:
        values = [normalize_text(row.get(text_column)) for row in rows]
        nonempty = [value for value in values if value]
        result["empty_" + text_column] = len(values) - len(nonempty)
        result["duplicate_" + text_column] = len(nonempty) - len(set(nonempty))

    if "category" in columns:
        counts = Counter((row.get("category") or "").strip() for row in rows)
        result["category_count"] = len([key for key in counts if key])
        result["category_distribution"] = dict(sorted(counts.items()))

    if "review_status" in columns:
        result["review_status_counts"] = dict(
            sorted(Counter((row.get("review_status") or "").strip()
                           for row in rows).items())
        )

    return result


def audit_resume_split(train: dict[str, Any], evaluation: dict[str, Any]) -> dict[str, Any]:
    train_path = AI_ROOT / train["path"]
    eval_path = AI_ROOT / evaluation["path"]
    train_rows, train_columns = read_csv(train_path) if train_path.exists() else ([], [])
    eval_rows, eval_columns = read_csv(eval_path) if eval_path.exists() else ([], [])

    if not train_rows or not eval_rows:
        return {"status": "NOT_RUN", "reason": "Training or evaluation CSV is missing/empty."}

    train_labels = {row.get("category", "").strip() for row in train_rows}
    eval_labels = {row.get("category", "").strip() for row in eval_rows}
    train_text = {normalize_text(row.get("text")) for row in train_rows}
    eval_text = {normalize_text(row.get("text")) for row in eval_rows}

    train_ids = {normalize_text(row.get("id")) for row in train_rows}
    eval_ids = {normalize_text(row.get("id")) for row in eval_rows}

    unseen_labels = sorted(label for label in eval_labels - train_labels if label)
    return {
        "status": "REVIEW_REQUIRED" if unseen_labels else "PASS",
        "train_rows": len(train_rows),
        "evaluation_rows": len(eval_rows),
        "train_categories": len(train_labels - {""}),
        "evaluation_categories": len(eval_labels - {""}),
        "evaluation_categories_not_seen_in_training": unseen_labels,
        "evaluation_rows_with_unseen_category": sum(
            1 for row in eval_rows if row.get("category", "").strip() in unseen_labels
        ),
        "exact_normalized_text_overlap": len(train_text & eval_text),
        "id_overlap": len(train_ids & eval_ids),
        "note": (
            "A category absent from training cannot be treated as a normal "
            "closed-set classification test. Report those rows separately."
        ),
    }


def audit_jsonl(relative_path: str, required_keys: tuple[str, ...]) -> dict[str, Any]:
    path = AI_ROOT / relative_path
    if not path.exists():
        return {"path": relative_path, "exists": False, "status": "MISSING"}
    rows = 0
    malformed = 0
    missing_fields = 0
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                item = json.loads(line)
                rows += 1
                if any(key not in item or item[key] in (None, "", []) for key in required_keys):
                    missing_fields += 1
            except json.JSONDecodeError:
                malformed += 1
    return {
        "path": relative_path,
        "exists": True,
        "rows": rows,
        "malformed_json_lines": malformed,
        "rows_missing_required_fields": missing_fields,
        "required_fields": list(required_keys),
        "status": "PASS" if malformed == 0 and missing_fields == 0 else "REVIEW_REQUIRED",
        "sha256": sha256_file(path),
    }


def build_report() -> dict[str, Any]:
    files = {
        "resume_train": csv_audit(
            "data/processed/c0ldsmi1e_train_cleaned.csv",
            ("id", "text", "category"), "id", "text"
        ),
        "resume_eval": csv_audit(
            "data/raw/c0ldsmi1e/eval.csv",
            ("id", "text", "category"), "id", "text"
        ),
        "essential_crosswalk": csv_audit(
            "data/processed/essential_skill_crosswalk.csv",
            ("onet_skill_key", "review_status"), "onet_skill_key"
        ),
        "software_crosswalk": csv_audit(
            "data/processed/software_skill_crosswalk.csv",
            ("onet_skill_key", "review_status"), "onet_skill_key"
        ),
        "essential_relationships": csv_audit(
            "data/processed/essential_skill_relationships.csv",
            ("onet_soc_code", "skill_label", "review_status")
        ),
        "software_relationships": csv_audit(
            "data/processed/software_skill_relationships.csv",
            ("onet_soc_code", "skill_label", "review_status")
        ),
        "onet_occupations": csv_audit(
            "data/processed/onet_occupations.csv",
            ("onet_soc_code", "occupation_title")
        ),
        "esco_skills": csv_audit(
            "data/processed/esco_skills.csv",
            ("source_id", "canonical_label")
        ),
        "jobspiq_demand": csv_audit(
            "data/processed/jobspiq_skill_demand.csv"
        ),
    }

    split = audit_resume_split(files["resume_train"], files["resume_eval"])
    jd = audit_jsonl(
        "data/processed/keerthanshetty_jd_examples.jsonl",
        ("title", "job_description", "required_skills_json")
    )

    metrics_path = AI_ROOT / "artifacts/model_metrics.json"
    model_path = AI_ROOT / "artifacts/resume_classifier.joblib"
    metrics: dict[str, Any] = {"exists": metrics_path.exists()}
    if metrics_path.exists():
        payload = json.loads(metrics_path.read_text(encoding="utf-8"))
        validation = payload.get("validation", {})
        metrics.update({
            "task": payload.get("task"),
            "train_rows": payload.get("train_rows"),
            "train_class_count": payload.get("train_class_count"),
            "validation_accuracy": validation.get("accuracy"),
            "validation_macro_f1": validation.get("macro_f1"),
            "validation_weighted_f1": validation.get("weighted_f1"),
            "provided_eval_rows": payload.get("provided_eval_rows"),
            "provided_eval_unseen_category_rows": payload.get("provided_eval_unseen_category_rows"),
            "provided_eval_unseen_categories": payload.get("provided_eval_unseen_categories", []),
            "warning": payload.get("warning"),
        })
    metrics["model_artifact_exists"] = model_path.exists()
    if model_path.exists():
        metrics["model_artifact_sha256"] = sha256_file(model_path)

    manifest_path = AI_ROOT / "data/processed/dataset_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}

    findings = []
    if split.get("evaluation_categories_not_seen_in_training"):
        findings.append(
            "Resume classifier evaluation contains category labels absent from training; "
            "report those rows separately or add a properly sourced training class."
        )
    for key in ("essential_crosswalk", "software_crosswalk"):
        counts = files[key].get("review_status_counts", {})
        if counts.get("PENDING", 0) or counts.get("UNMATCHED", 0):
            findings.append(
                f"{key} still contains PENDING/UNMATCHED mappings; do not use these "
                "as approved canonical equivalences."
            )
    if not metrics.get("model_artifact_exists"):
        findings.append("Resume classifier artifact is missing; inference must remain unavailable.")
    findings.append(
        "This audit is local-file-only. It does not verify PostgreSQL import counts, "
        "API integration, model approval, or production inference."
    )

    return {
        "report_name": "THRIVYA Phase 6 Data and Model Preflight",
        "phase": "6.1",
        "scope": "Read-only local dataset and baseline metadata audit",
        "dataset_manifest_as_of": manifest.get("as_of_cutoff"),
        "files": files,
        "resume_train_eval_split": split,
        "job_description_dataset": jd,
        "existing_resume_classifier": metrics,
        "findings": findings,
        "safety": {
            "database_mutated": False,
            "model_trained": False,
            "model_activated": False,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        default=str(AI_ROOT / "reports/phase6_preflight_report.json"),
        help="Output JSON path (default: ai-service/reports/phase6_preflight_report.json)",
    )
    args = parser.parse_args()

    report = build_report()
    output = Path(args.output)
    if not output.is_absolute():
        output = (Path.cwd() / output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print("THRIVYA Phase 6.1 preflight")
    print(f"Manifest cutoff: {report.get('dataset_manifest_as_of')}")
    print(f"Resume train/eval: {report['resume_train_eval_split'].get('train_rows')} / "
          f"{report['resume_train_eval_split'].get('evaluation_rows')}")
    print("Unseen evaluation categories:",
          report["resume_train_eval_split"].get("evaluation_categories_not_seen_in_training", []))
    print("Resume classifier macro-F1:",
          report["existing_resume_classifier"].get("validation_macro_f1"))
    print(f"Report written: {output}")
    print("Review the findings before retraining or activating any model.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
