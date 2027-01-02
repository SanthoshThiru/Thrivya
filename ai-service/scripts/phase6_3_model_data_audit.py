\
"""Read-only Phase 6.3 audit for resume evaluation and JD label quality.

Uses the original KeerthanShetty Parquet as the source of truth. The existing
processed JSONL is audited for malformed physical lines but is never used as
the authoritative JD source.

Run from ai-service:
    python scripts/phase6_3_model_data_audit.py

This script does not train, overwrite model artifacts, write to PostgreSQL,
approve taxonomy mappings, or activate models.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

AI_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TRAIN = AI_ROOT / "data/processed/c0ldsmi1e_train_cleaned.csv"
DEFAULT_EVAL = AI_ROOT / "data/raw/c0ldsmi1e/eval.csv"
DEFAULT_JD_PARQUET = AI_ROOT / "data/raw/keerthanshetty/train-00000-of-00001.parquet"
LEGACY_JD_JSONL = AI_ROOT / "data/processed/keerthanshetty_jd_examples.jsonl"
REPORT_DIR = AI_ROOT / "reports"
REQUIRED_RESUME_COLUMNS = {"id", "text", "category"}
REQUIRED_JD_COLUMNS = {"title", "job_description", "required_skills"}


def is_missing(value: Any) -> bool:
    if value is None or type(value).__name__ in {"NAType", "NaTType"}:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    # Handles pandas.NA / numpy NaN without requiring pandas at import time.
    try:
        result = value != value
        if isinstance(result, bool):
            return result
    except Exception:
        pass
    return False


def clean_string(value: Any) -> str:
    return "" if is_missing(value) else str(value).strip()


def normalize_text(value: Any) -> str:
    return " ".join(clean_string(value).split()).casefold()


def read_csv_rows(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise FileNotFoundError(f"Required CSV not found: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = REQUIRED_RESUME_COLUMNS - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path.name} missing columns: {sorted(missing)}")
        return list(reader)


def duplicate_count(values: Iterable[str]) -> int:
    normalized = [normalize_text(value) for value in values]
    normalized = [value for value in normalized if value]
    return len(normalized) - len(set(normalized))


def audit_resume_rows(
    train_rows: list[dict[str, Any]],
    eval_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    train_texts = [normalize_text(row.get("text")) for row in train_rows]
    eval_texts = [normalize_text(row.get("text")) for row in eval_rows]
    train_ids = {normalize_text(row.get("id")) for row in train_rows} - {""}
    eval_ids = {normalize_text(row.get("id")) for row in eval_rows} - {""}
    train_categories = {
        str(row.get("category") or "").strip()
        for row in train_rows
        if str(row.get("category") or "").strip()
    }
    eval_categories = {
        str(row.get("category") or "").strip()
        for row in eval_rows
        if str(row.get("category") or "").strip()
    }
    unseen = sorted(eval_categories - train_categories)
    overlap_text = set(train_texts) & set(eval_texts)
    train_duplicates = duplicate_count(train_texts)
    eval_duplicates = duplicate_count(eval_texts)
    id_overlap = sorted(train_ids & eval_ids)

    eval_category_counts = Counter(
        str(row.get("category") or "").strip() for row in eval_rows
    )
    unseen_row_count = sum(eval_category_counts.get(label, 0) for label in unseen)

    warnings = []
    if unseen:
        warnings.append(
            "Evaluation contains categories absent from training. Report these "
            "as unseen-category cases, not ordinary closed-set classification."
        )
    if overlap_text:
        warnings.append(
            "Exact normalized resume text appears in both train and evaluation; "
            "investigate possible split leakage."
        )
    if id_overlap:
        warnings.append(
            "Resume IDs overlap between train and evaluation; investigate provenance."
        )
    if train_duplicates or eval_duplicates:
        warnings.append(
            "Duplicate normalized resume text exists within at least one split."
        )

    return {
        "train_rows": len(train_rows),
        "evaluation_rows": len(eval_rows),
        "train_categories": len(train_categories),
        "evaluation_categories": len(eval_categories),
        "train_category_counts": dict(sorted(Counter(
            str(row.get("category") or "").strip() for row in train_rows
        ).items())),
        "evaluation_category_counts": dict(sorted(eval_category_counts.items())),
        "evaluation_categories_not_seen_in_training": unseen,
        "evaluation_rows_with_unseen_category": unseen_row_count,
        "train_duplicate_normalized_text_rows": train_duplicates,
        "evaluation_duplicate_normalized_text_rows": eval_duplicates,
        "exact_normalized_text_overlap_between_splits": len(overlap_text),
        "id_overlap_between_splits": len(id_overlap),
        "id_overlap_sample": id_overlap[:20],
        "status": "REVIEW_REQUIRED" if warnings else "PASS",
        "warnings": warnings,
        "evaluation_protocol": {
            "known_category_metrics": (
                "Calculate only on evaluation rows whose labels exist in training."
            ),
            "unseen_category_metrics": (
                "Report separately as open-set / out-of-taxonomy cases; do not "
                "pretend a closed-set classifier can predict a class it never saw."
            ),
            "split_integrity": (
                "Check duplicate text and IDs. If person-level identity exists, "
                "group all records from the same person into one split."
            ),
        },
    }


def parse_skill_labels(value: Any) -> tuple[list[str], str]:
    """Parse labels conservatively; never invent labels from free-form text."""
    if is_missing(value):
        return [], "EMPTY"
    if isinstance(value, (list, tuple)):
        parsed = list(value)
    elif isinstance(value, str):
        if not value.strip():
            return [], "EMPTY"
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return [], "MALFORMED"
    else:
        try:
            # Supports numpy/arrow arrays without importing their libraries.
            parsed = list(value)
        except TypeError:
            return [], "MALFORMED"

    if not isinstance(parsed, list):
        return [], "MALFORMED"
    cleaned = []
    for item in parsed:
        if isinstance(item, str) and item.strip():
            cleaned.append(item.strip())
        elif isinstance(item, dict):
            # Preserve structured labels as JSON strings for reviewer inspection.
            cleaned.append(json.dumps(item, ensure_ascii=False, sort_keys=True))
        elif item is not None:
            cleaned.append(str(item).strip())
    cleaned = [item for item in cleaned if item]
    return cleaned, "LABELED" if cleaned else "EMPTY"


def stable_record_id(record: dict[str, Any], index: int) -> str:
    source = "\x1f".join([
        str(index),
        clean_string(record.get("title")),
        clean_string(record.get("source")),
        clean_string(record.get("job_description")),
    ])
    return hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]


def audit_jd_records(records: list[dict[str, Any]]) -> dict[str, Any]:
    missing_title = 0
    missing_description = 0
    label_states = Counter()
    sources = Counter()
    normalized_descriptions = []
    skill_counts = []
    duplicate_title_description = 0

    for row in records:
        title = clean_string(row.get("title"))
        description = clean_string(row.get("job_description"))
        if not title:
            missing_title += 1
        if not description:
            missing_description += 1
        source = clean_string(row.get("source")) or "UNKNOWN"
        sources[source] += 1
        labels, state = parse_skill_labels(row.get("required_skills"))
        label_states[state] += 1
        if state == "LABELED":
            skill_counts.append(len(labels))
        normalized_descriptions.append(normalize_text(description))

    duplicate_description_rows = duplicate_count(normalized_descriptions)
    structural_issues = missing_title or missing_description or label_states["MALFORMED"]
    return {
        "rows": len(records),
        "source_counts": dict(sorted(sources.items())),
        "missing_title_rows": missing_title,
        "missing_job_description_rows": missing_description,
        "generated_skill_label_states": dict(sorted(label_states.items())),
        "rows_with_nonempty_generated_labels": label_states["LABELED"],
        "rows_with_empty_generated_labels": label_states["EMPTY"],
        "rows_with_malformed_generated_labels": label_states["MALFORMED"],
        "duplicate_normalized_job_description_rows": duplicate_description_rows,
        "mean_generated_skills_per_labeled_row": (
            round(sum(skill_counts) / len(skill_counts), 3) if skill_counts else None
        ),
        "generated_label_warning": (
            "Dataset-provided skill labels are weak/silver labels. They are not "
            "independent human ground truth and must not be presented as such."
        ),
        "status": "REVIEW_REQUIRED" if structural_issues else "PASS_WITH_WEAK_LABELS",
    }


def audit_legacy_jsonl(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"exists": False, "status": "MISSING"}
    valid = 0
    malformed = 0
    malformed_line_numbers = []
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                json.loads(line)
                valid += 1
            except json.JSONDecodeError:
                malformed += 1
                if len(malformed_line_numbers) < 50:
                    malformed_line_numbers.append(line_number)
    return {
        "exists": True,
        "valid_json_lines": valid,
        "malformed_physical_lines": malformed,
        "malformed_line_number_sample": malformed_line_numbers,
        "status": "REVIEW_REQUIRED" if malformed else "PASS",
        "note": (
            "This legacy processed file is diagnostic only. The original Parquet "
            "dataset is the authoritative source for rebuilding valid records."
        ),
    }


def load_jd_parquet(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(f"Original JD Parquet dataset not found: {path}")
    try:
        import pandas as pd
    except ImportError as exc:
        raise RuntimeError("pandas is required; install ai-service requirements.txt") from exc

    try:
        frame = pd.read_parquet(path)
    except Exception as exc:
        raise RuntimeError(
            "Could not read the original Parquet dataset. Ensure pyarrow is "
            "installed from ai-service/requirements.txt."
        ) from exc

    missing = REQUIRED_JD_COLUMNS - set(frame.columns)
    if missing:
        raise ValueError(f"JD Parquet is missing required columns: {sorted(missing)}")
    return frame.to_dict(orient="records")


def write_validated_jd_jsonl(
    records: list[dict[str, Any]], output_path: Path
) -> tuple[int, int]:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    malformed = 0
    with output_path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in records:
            skills, state = parse_skill_labels(row.get("required_skills"))
            if state == "MALFORMED":
                malformed += 1
            item = {
                "title": clean_string(row.get("title")),
                "source": clean_string(row.get("source")),
                "job_description": clean_string(row.get("job_description")),
                "summary": clean_string(row.get("summary")),
                "required_skills_json": json.dumps(
                    skills, ensure_ascii=False, separators=(",", ":")
                ),
                "label_quality": "WEAK_SILVER_LABEL" if skills else (
                    "EMPTY_OR_MISSING_LABEL" if state == "EMPTY" else "MALFORMED_SOURCE_LABEL"
                ),
            }
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")
            written += 1
    return written, malformed


def annotation_sample(records: list[dict[str, Any]], sample_size: int = 100) -> list[dict[str, str]]:
    """Deterministic round-robin sample across source and label-presence strata."""
    strata: dict[tuple[str, str], list[tuple[str, int, dict[str, Any]]]] = defaultdict(list)
    for index, row in enumerate(records):
        labels, state = parse_skill_labels(row.get("required_skills"))
        source = clean_string(row.get("source")) or "UNKNOWN"
        group = "HAS_WEAK_LABELS" if state == "LABELED" else "EMPTY_OR_INVALID_LABELS"
        digest = stable_record_id(row, index)
        strata[(source, group)].append((digest, index, row))

    for group in strata.values():
        group.sort(key=lambda item: item[0])

    selected = []
    keys = sorted(strata)
    while len(selected) < min(sample_size, len(records)):
        progressed = False
        for key in keys:
            if strata[key] and len(selected) < sample_size:
                selected.append(strata[key].pop(0))
                progressed = True
        if not progressed:
            break

    result = []
    for digest, index, row in selected:
        generated, state = parse_skill_labels(row.get("required_skills"))
        result.append({
            "record_id": digest,
            "source": clean_string(row.get("source")),
            "title": clean_string(row.get("title")),
            "job_description": clean_string(row.get("job_description")),
            "generated_required_skills_json": json.dumps(
                generated, ensure_ascii=False
            ),
            "generated_label_quality": (
                "WEAK_SILVER_LABEL" if state == "LABELED" else state
            ),
            "human_reviewed_required_skills_json": "",
            "review_status": "TODO",
            "reviewer_id_or_initials": "",
            "review_notes": "",
        })
    return result


def write_annotation_csv(rows: list[dict[str, str]], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    columns = [
        "record_id", "source", "title", "job_description",
        "generated_required_skills_json", "generated_label_quality",
        "human_reviewed_required_skills_json", "review_status",
        "reviewer_id_or_initials", "review_notes",
    ]
    with output_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def read_model_metrics(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"exists": False, "path": str(path)}
    payload = json.loads(path.read_text(encoding="utf-8"))
    validation = payload.get("validation") or {}
    return {
        "exists": True,
        "path": str(path),
        "task": payload.get("task"),
        "model": payload.get("model") or payload.get("classifier", {}).get("type", "not declared"),
        "validation_method": payload.get("primary_validation_method"),
        "train_rows": payload.get("train_rows"),
        "train_class_count": payload.get("train_class_count"),
        "validation_accuracy": validation.get("accuracy"),
        "validation_macro_f1": validation.get("macro_f1"),
        "validation_weighted_f1": validation.get("weighted_f1"),
        "provided_eval_rows": payload.get("provided_eval_rows"),
        "provided_eval_shared_category_rows": payload.get("provided_eval_shared_category_rows"),
        "provided_eval_unseen_category_rows": payload.get("provided_eval_unseen_category_rows"),
        "provided_eval_unseen_categories": payload.get("provided_eval_unseen_categories", []),
    }


def build_report(
    train_path: Path = DEFAULT_TRAIN,
    eval_path: Path = DEFAULT_EVAL,
    jd_parquet_path: Path = DEFAULT_JD_PARQUET,
    legacy_jsonl_path: Path = LEGACY_JD_JSONL,
) -> tuple[dict[str, Any], list[dict[str, str]], list[dict[str, Any]]]:
    train_rows = read_csv_rows(train_path)
    eval_rows = read_csv_rows(eval_path)
    resume = audit_resume_rows(train_rows, eval_rows)

    jd_records = load_jd_parquet(jd_parquet_path)
    jd = audit_jd_records(jd_records)
    legacy = audit_legacy_jsonl(legacy_jsonl_path)

    model_metrics = [
        read_model_metrics(AI_ROOT / "artifacts/model_metrics.json"),
        read_model_metrics(AI_ROOT / "artifacts/resume_classifier_svm_c2_metrics.json"),
    ]
    report = {
        "report_name": "THRIVYA Phase 6.3 Model Evaluation and Dataset Quality",
        "phase": "6.3",
        "scope": "Read-only evaluation-data audit and human-review preparation",
        "resume_evaluation": resume,
        "resume_model_metrics_artifacts": model_metrics,
        "jd_dataset": jd,
        "legacy_processed_jd_jsonl": legacy,
        "outputs": {
            "validated_jd_jsonl": "data/processed/keerthanshetty_jd_examples_validated.jsonl",
            "human_annotation_queue": "reports/phase6_3_jd_annotation_queue.csv",
            "annotation_sample_size": min(100, len(jd_records)),
        },
        "safety": {
            "database_mutated": False,
            "model_trained": False,
            "model_artifacts_overwritten": False,
            "model_activated": False,
            "taxonomy_mappings_changed": False,
        },
        "decision": (
            "REVIEW_REQUIRED" if resume["status"] == "REVIEW_REQUIRED"
            or jd["status"] == "REVIEW_REQUIRED"
            or legacy.get("status") == "REVIEW_REQUIRED"
            else "PASS_WITH_WEAK_LABELS"
        ),
    }
    return report, annotation_sample(jd_records, 100), jd_records


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train", type=Path, default=DEFAULT_TRAIN)
    parser.add_argument("--eval", type=Path, default=DEFAULT_EVAL)
    parser.add_argument("--jd-parquet", type=Path, default=DEFAULT_JD_PARQUET)
    parser.add_argument("--legacy-jsonl", type=Path, default=LEGACY_JD_JSONL)
    parser.add_argument(
        "--report", type=Path,
        default=REPORT_DIR / "phase6_3_model_data_audit.json",
    )
    parser.add_argument(
        "--validated-jd-jsonl", type=Path,
        default=AI_ROOT / "data/processed/keerthanshetty_jd_examples_validated.jsonl",
    )
    parser.add_argument(
        "--annotation-queue", type=Path,
        default=REPORT_DIR / "phase6_3_jd_annotation_queue.csv",
    )
    args = parser.parse_args()

    report, queue, jd_records = build_report(
        args.train, args.eval, args.jd_parquet, args.legacy_jsonl
    )
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    written, malformed_labels = write_validated_jd_jsonl(jd_records, args.validated_jd_jsonl)
    write_annotation_csv(queue, args.annotation_queue)

    print("THRIVYA Phase 6.3 model/data audit")
    print(f"Resume train/eval: {report['resume_evaluation']['train_rows']} / "
          f"{report['resume_evaluation']['evaluation_rows']}")
    print("Unseen resume categories:",
          report["resume_evaluation"]["evaluation_categories_not_seen_in_training"])
    print("Resume text overlap:",
          report["resume_evaluation"]["exact_normalized_text_overlap_between_splits"])
    print(f"JD Parquet rows: {report['jd_dataset']['rows']}")
    print("Legacy malformed JSONL physical lines:",
          report["legacy_processed_jd_jsonl"].get("malformed_physical_lines", 0))
    print(f"Validated JD JSONL rows written: {written}")
    print(f"Human review queue rows written: {len(queue)}")
    print(f"Report written: {args.report}")
    print("No model was trained or activated; no database was modified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
