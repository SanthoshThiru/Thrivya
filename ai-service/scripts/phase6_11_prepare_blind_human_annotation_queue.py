"""THRIVYA Phase 6.11: prepare a blind human-review queue on the Phase 6.10 test set.

This script does not generate human labels, train a model, or modify application data.
It exports the held-out test descriptions without silver labels or model predictions.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
from typing import Any

AI_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA = AI_ROOT / "data" / "processed" / "phase6_8_jd_skill_dataset_silver" / "test.jsonl"
DEFAULT_COMPARISON = AI_ROOT / "reports" / "phase6_10_model_comparison.json"
DEFAULT_QUEUE = AI_ROOT / "reports" / "phase6_11_blind_human_annotation_queue.csv"
DEFAULT_REPORT = AI_ROOT / "reports" / "phase6_11_annotation_queue_manifest.json"
BATCH_SIZE = 50
QUEUE_FIELDS = [
    "record_id",
    "source",
    "title",
    "job_description",
    "human_reviewed_required_skills_json",
    "review_status",
    "reviewer_id_or_initials",
    "review_notes",
    "batch_number",
]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_test_records(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(f"Phase 6.8 test split not found: {path}")
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path.name}:{line_number}: invalid JSON") from exc
            if not isinstance(item, dict):
                raise ValueError(f"{path.name}:{line_number}: expected a JSON object")
            record_id = str(item.get("record_id", "")).strip()
            title = str(item.get("title", "")).strip()
            description = str(item.get("text", "")).strip()
            label_quality = str(item.get("label_quality", "")).upper()
            if not record_id or not title or not description:
                raise ValueError(f"{path.name}:{line_number}: record_id, title and text are required")
            if record_id in seen:
                raise ValueError(f"{path.name}:{line_number}: duplicate record_id {record_id}")
            if label_quality != "WEAK_SILVER_LABEL":
                raise ValueError(f"{path.name}:{line_number}: expected weak/silver source provenance")
            seen.add(record_id)
            rows.append({
                "record_id": record_id,
                "source": str(item.get("source", "")).strip(),
                "title": title,
                "job_description": description,
            })
    if not rows:
        raise ValueError("Phase 6.8 test split contains no records")
    return rows


def validate_comparison(path: Path, expected_count: int) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Phase 6.10 comparison report not found: {path}")
    report = json.loads(path.read_text(encoding="utf-8"))
    if report.get("phase") != "6.10":
        raise ValueError("Comparison report is not from Phase 6.10")
    if report.get("status") != "COMPARISON_COMPLETED_ON_SHARED_SILVER_TEST_SET":
        raise ValueError("Phase 6.10 comparison is not marked complete")
    if int(report.get("test_record_count", -1)) != expected_count:
        raise ValueError("Phase 6.10 test count does not match the Phase 6.8 test split")
    basis = str(report.get("evaluation_basis", "")).casefold()
    if "silver" not in basis:
        raise ValueError("Phase 6.10 report does not declare silver-label evaluation provenance")
    return report


def build_queue(rows: list[dict[str, Any]], batch_size: int = BATCH_SIZE) -> list[dict[str, str]]:
    if batch_size < 1:
        raise ValueError("batch_size must be positive")
    queue: list[dict[str, str]] = []
    for index, row in enumerate(rows):
        queue.append({
            **row,
            "human_reviewed_required_skills_json": "",
            "review_status": "TODO",
            "reviewer_id_or_initials": "",
            "review_notes": "",
            "batch_number": str(index // batch_size + 1),
        })
    return queue


def prepare_queue(
    data_path: Path = DEFAULT_DATA,
    comparison_path: Path = DEFAULT_COMPARISON,
    queue_path: Path = DEFAULT_QUEUE,
    report_path: Path = DEFAULT_REPORT,
    batch_size: int = BATCH_SIZE,
    overwrite: bool = False,
) -> dict[str, Any]:
    existing = [str(path) for path in (queue_path, report_path) if path.exists()]
    if existing and not overwrite:
        raise FileExistsError(
            "Phase 6.11 output already exists: " + ", ".join(existing)
            + ". Back up the files and pass --overwrite only if replacement is intentional."
        )
    rows = load_test_records(data_path)
    comparison = validate_comparison(comparison_path, len(rows))
    queue = build_queue(rows, batch_size=batch_size)

    queue_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with queue_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=QUEUE_FIELDS)
        writer.writeheader()
        writer.writerows(queue)

    batches = (len(queue) + batch_size - 1) // batch_size
    manifest = {
        "phase": "6.11",
        "status": "BLIND_HUMAN_ANNOTATION_QUEUE_PREPARED",
        "purpose": "Prepare human ground-truth annotations for the exact Phase 6.10 held-out test records.",
        "record_count": len(queue),
        "batch_size": batch_size,
        "batch_count": batches,
        "source_test_split": str(data_path),
        "source_test_split_sha256": sha256_file(data_path),
        "phase6_10_comparison_report": str(comparison_path),
        "phase6_10_comparison_report_sha256": sha256_file(comparison_path),
        "annotation_policy": {
            "blind_review": True,
            "silver_labels_exported": False,
            "model_predictions_exported": False,
            "human_labels_generated": False,
            "review_status_initial_value": "TODO",
            "approval_rule": "Only a human-reviewed, valid JSON string array with reviewer initials and APPROVED status may count as ground truth.",
        },
        "batching": "Rows are kept in source test-split order and assigned sequential batch numbers; batch number is workflow organization, not a sampling weight.",
        "outputs": {
            "annotation_queue_csv": str(queue_path),
            "manifest_json": str(report_path),
        },
        "safety": {
            "model_trained": False,
            "model_activated": False,
            "database_modified": False,
            "taxonomy_modified": False,
            "source_dataset_modified": False,
        },
        "next_step": "Human reviewers must read each full job description and enter only genuinely required skills. Do not copy silver labels or model predictions as human labels.",
    }
    report_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch-size", type=int, default=BATCH_SIZE)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    manifest = prepare_queue(batch_size=args.batch_size, overwrite=args.overwrite)
    print("THRIVYA Phase 6.11 blind human annotation queue")
    print(f"Records: {manifest['record_count']}")
    print(f"Batch size: {manifest['batch_size']}")
    print(f"Batches: {manifest['batch_count']}")
    print(f"Status: {manifest['status']}")
    print(f"Queue: {manifest['outputs']['annotation_queue_csv']}")
    print(f"Manifest: {manifest['outputs']['manifest_json']}")
    print("No human labels generated; no model trained or activated; no database/taxonomy modified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
