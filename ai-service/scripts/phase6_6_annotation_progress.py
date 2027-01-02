"""Phase 6.6: audit human annotation progress for JD skill extraction.

Run from ai-service:
    python scripts/phase6_6_annotation_progress.py

This tool does not create labels. It checks reviewer-entered annotations,
reports progress, and exports rows that still need review.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from typing import Any

AI_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = AI_ROOT / "reports" / "phase6_4_jd_annotations.csv"
DEFAULT_REPORT = AI_ROOT / "reports" / "phase6_6_annotation_progress.json"
DEFAULT_QUEUE = AI_ROOT / "reports" / "phase6_6_annotation_remaining_queue.csv"
VALID_STATUSES = {"TODO", "NEEDS_REVIEW", "APPROVED", "REJECTED"}
REQUIRED_COLUMNS = {
    "record_id", "title", "job_description",
    "human_reviewed_required_skills_json", "review_status",
    "reviewer_id_or_initials",
}


def parse_human_skills(raw: str, record_id: str) -> list[str]:
    try:
        value = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{record_id}: human skill labels must be valid JSON") from exc
    if not isinstance(value, list):
        raise ValueError(f"{record_id}: human skill labels must be a JSON array")
    result: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{record_id}: every human skill must be a non-empty string")
        skill = " ".join(item.split())
        key = skill.casefold()
        if key not in seen:
            seen.add(key)
            result.append(skill)
    return result


def audit_annotations(input_path: Path) -> tuple[dict[str, Any], list[dict[str, str]]]:
    if not input_path.is_file():
        raise FileNotFoundError(f"Annotation CSV not found: {input_path}")

    with input_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        columns = set(reader.fieldnames or [])
        missing = REQUIRED_COLUMNS - columns
        if missing:
            raise ValueError(f"Annotation CSV missing required columns: {sorted(missing)}")
        rows = list(reader)

    seen_ids: set[str] = set()
    status_counts: Counter[str] = Counter()
    errors: list[str] = []
    pending: list[dict[str, str]] = []
    approved_valid = 0
    rejected = 0

    for line_number, row in enumerate(rows, start=2):
        record_id = (row.get("record_id") or "").strip()
        row_errors: list[str] = []
        if not record_id:
            row_errors.append(f"CSV line {line_number}: blank record_id")
        elif record_id in seen_ids:
            row_errors.append(f"CSV line {line_number}: duplicate record_id {record_id}")
        else:
            seen_ids.add(record_id)

        status = (row.get("review_status") or "TODO").strip().upper()
        status_counts[status or "BLANK"] += 1
        if status not in VALID_STATUSES:
            row_errors.append(f"{record_id or line_number}: invalid review_status '{status}'")

        if status == "APPROVED":
            try:
                parse_human_skills(
                    (row.get("human_reviewed_required_skills_json") or "").strip(),
                    record_id or f"line {line_number}",
                )
            except ValueError as exc:
                row_errors.append(str(exc))
            if not (row.get("reviewer_id_or_initials") or "").strip():
                row_errors.append(f"{record_id or line_number}: APPROVED row requires reviewer initials")
            if not row_errors:
                approved_valid += 1
        elif status == "REJECTED":
            rejected += 1
        else:
            pending.append(row)

        if row_errors:
            errors.extend(row_errors)
            if status == "APPROVED":
                pending.append(row)

    total = len(rows)
    report = {
        "report_name": "THRIVYA Phase 6.6 Human Annotation Progress Audit",
        "phase": "6.6",
        "status": (
            "READY_FOR_BENCHMARK" if approved_valid > 0 and not errors
            else "REVIEW_IN_PROGRESS" if total > 0
            else "NO_ANNOTATION_ROWS"
        ),
        "input_file": str(input_path),
        "total_rows": total,
        "review_status_counts": dict(sorted(status_counts.items())),
        "valid_approved_annotations": approved_valid,
        "rejected_annotations": rejected,
        "pending_or_invalid_rows": len(pending),
        "completion_fraction": round(approved_valid / total, 6) if total else 0.0,
        "validation_errors": errors,
        "ground_truth_policy": (
            "Only rows marked APPROVED with valid JSON skill arrays and reviewer "
            "initials are counted as valid human annotations. This script never "
            "generates or infers human labels."
        ),
        "next_step": (
            "Run the Phase 6.4 benchmark with the Phase 6.5 prediction CSV after "
            "reviewing and approving annotations. Inspect validation errors first."
            if approved_valid > 0 and not errors
            else "Review the remaining queue, enter human labels, and mark rows "
                 "APPROVED only after a human has checked the full job description."
        ),
        "safety": {
            "human_labels_generated": False,
            "model_trained": False,
            "model_activated": False,
            "database_mutated": False,
            "taxonomy_mappings_changed": False,
        },
    }
    return report, pending


def write_queue(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = [
        "record_id", "source", "title", "job_description",
        "generated_required_skills_json", "generated_label_quality",
        "human_reviewed_required_skills_json", "review_status",
        "reviewer_id_or_initials", "review_notes",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--queue", type=Path, default=DEFAULT_QUEUE)
    args = parser.parse_args()

    report, pending = audit_annotations(args.input)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    write_queue(args.queue, pending)

    print("THRIVYA Phase 6.6 human annotation progress audit")
    print(f"Total JD rows: {report['total_rows']}")
    print(f"Valid approved annotations: {report['valid_approved_annotations']}")
    print(f"Rejected annotations: {report['rejected_annotations']}")
    print(f"Pending or invalid rows: {report['pending_or_invalid_rows']}")
    print(f"Validation errors: {len(report['validation_errors'])}")
    print(f"Status: {report['status']}")
    print(f"Progress report: {args.report.resolve()}")
    print(f"Remaining review queue: {args.queue.resolve()}")
    print("No human labels were generated; no model was trained or activated.")
    return 1 if report["validation_errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
