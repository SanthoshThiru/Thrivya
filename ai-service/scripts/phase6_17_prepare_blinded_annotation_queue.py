"""Create a blinded human-annotation queue from the frozen Phase 6.8 test split.

The queue intentionally excludes weak labels and model predictions to reduce
confirmation bias. Human annotations must be completed by a reviewer.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any

AI_DIR = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = AI_DIR / "data" / "processed" / "phase6_8_jd_skill_dataset_silver" / "test.jsonl"
DEFAULT_OUTPUT = AI_DIR / "reports" / "phase6_17_blinded_human_annotation_queue.csv"
FIELDS = [
    "record_id", "source", "title", "job_description",
    "human_reviewed_required_skills_json", "review_status",
    "reviewer_id_or_initials", "review_notes",
]


def load_records(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON on line {line_number}.") from exc
            if not isinstance(item, dict):
                raise ValueError(f"JSONL line {line_number} must be an object.")
            record_id = str(item.get("record_id", "")).strip()
            title = str(item.get("title", "")).strip()
            description = str(item.get("text", item.get("job_description", ""))).strip()
            if not record_id or not title or not description:
                raise ValueError(f"Missing record_id, title or description on line {line_number}.")
            if record_id in seen:
                raise ValueError(f"Duplicate record_id in input: {record_id}")
            seen.add(record_id)
            records.append({
                "record_id": record_id,
                "source": str(item.get("source", "")).strip(),
                "title": title,
                "job_description": description,
            })
    if not records:
        raise ValueError("Input JSONL contains no usable records.")
    return records


def create_queue(input_path: Path = DEFAULT_INPUT, output_path: Path = DEFAULT_OUTPUT,
                 overwrite: bool = False) -> int:
    records = load_records(input_path)
    if output_path.exists() and not overwrite:
        raise FileExistsError(f"Output already exists: {output_path}. Back it up and pass --overwrite.")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        for record in records:
            writer.writerow({
                **record,
                "human_reviewed_required_skills_json": "",
                "review_status": "PENDING",
                "reviewer_id_or_initials": "",
                "review_notes": "",
            })
    return len(records)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    count = create_queue(args.input, args.output, args.overwrite)
    print("THRIVYA Phase 6.17 blinded human-annotation queue")
    print(f"Records: {count}")
    print(f"Queue: {args.output}")
    print("Weak labels and model predictions are intentionally omitted from the reviewer file.")
    print("No model, database, taxonomy or registry state was modified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
