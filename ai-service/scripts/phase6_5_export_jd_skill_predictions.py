"""Phase 6.5: export ESCO phrase-matcher baseline candidates for JD benchmark.

Run from ai-service:
    python scripts/phase6_5_export_jd_skill_predictions.py

This is a deterministic taxonomy phrase-matching baseline, not a trained ML model.
Its outputs are candidate skills, not verified job requirements. The output CSV
is compatible with the optional prediction input of the Phase 6.4 benchmark.
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from pathlib import Path
from typing import Any

AI_ROOT = Path(__file__).resolve().parents[1]
if str(AI_ROOT) not in sys.path:
    sys.path.insert(0, str(AI_ROOT))

DEFAULT_INPUT = AI_ROOT / "reports" / "phase6_4_jd_annotations.csv"
DEFAULT_OUTPUT = AI_ROOT / "reports" / "phase6_5_jd_skill_predictions.csv"
DEFAULT_REPORT = AI_ROOT / "reports" / "phase6_5_jd_skill_prediction_audit.json"
MODEL_NAME = "esco_exact_phrase_candidate_baseline"
MODEL_VERSION = "ESCO_ARCHIVE:EXACT_CANONICAL_LABEL_OR_ALIAS:v1"


def read_rows(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise FileNotFoundError(f"Input annotation CSV not found: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"record_id", "title", "job_description"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"Input CSV missing required columns: {sorted(missing)}")
        rows = list(reader)
    seen: set[str] = set()
    for line, row in enumerate(rows, start=2):
        record_id = (row.get("record_id") or "").strip()
        if not record_id:
            raise ValueError(f"Input CSV line {line}: record_id is blank")
        if record_id in seen:
            raise ValueError(f"Input CSV line {line}: duplicate record_id {record_id}")
        seen.add(record_id)
        if not (row.get("title") or "").strip():
            raise ValueError(f"Input CSV line {line}: title is blank for {record_id}")
        if not (row.get("job_description") or "").strip():
            raise ValueError(f"Input CSV line {line}: job_description is blank for {record_id}")
    return rows


def export_predictions(input_path: Path, output_path: Path) -> dict[str, Any]:
    # Imported here so unit tests can replace the extractor cleanly.
    from services.jd_skill_extractor import extract_jd_skill_candidates

    rows = read_rows(input_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    candidate_counts: list[int] = []
    ambiguous_counts: list[int] = []
    output_rows: list[dict[str, str]] = []

    for row in rows:
        result = extract_jd_skill_candidates(
            row["title"].strip(), row["job_description"].strip()
        )
        candidates = result.get("candidates", [])
        skills: list[str] = []
        seen: set[str] = set()
        for candidate in candidates:
            skill = str(candidate.get("skill", "")).strip()
            key = " ".join(skill.casefold().split())
            if skill and key not in seen:
                seen.add(key)
                skills.append(skill)
        ambiguous = sum(1 for item in candidates if item.get("ambiguous_phrase"))
        candidate_counts.append(len(skills))
        ambiguous_counts.append(ambiguous)
        output_rows.append({
            "record_id": row["record_id"].strip(),
            "predicted_required_skills_json": json.dumps(skills, ensure_ascii=False),
            "model_name": MODEL_NAME,
            "model_version": MODEL_VERSION,
            "matching_method": str(result.get("matching_method", "UNSPECIFIED")),
            "candidate_count": str(len(skills)),
            "ambiguous_candidate_count": str(ambiguous),
        })

    columns = [
        "record_id", "predicted_required_skills_json", "model_name",
        "model_version", "matching_method", "candidate_count",
        "ambiguous_candidate_count",
    ]
    with output_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(output_rows)

    report = {
        "report_name": "THRIVYA Phase 6.5 JD Skill Candidate Baseline Export",
        "phase": "6.5",
        "status": "EXPORTED" if rows else "NO_INPUT_ROWS",
        "input_file": str(input_path),
        "output_file": str(output_path),
        "input_rows": len(rows),
        "prediction_rows": len(output_rows),
        "model_name": MODEL_NAME,
        "model_version": MODEL_VERSION,
        "method": "Exact ESCO canonical-label and alias phrase matching",
        "candidate_count": {
            "total": sum(candidate_counts),
            "mean_per_record": round(statistics.mean(candidate_counts), 4) if candidate_counts else 0.0,
            "maximum_per_record": max(candidate_counts, default=0),
        },
        "ambiguous_candidate_count_total": sum(ambiguous_counts),
        "interpretation": [
            "This is a deterministic taxonomy-matching baseline, not a trained ML model.",
            "Extracted phrases are candidates and are not proof that a skill is required.",
            "Mentions in company descriptions, benefits, negations, or incidental text may be false positives.",
            "No semantic synonym inference or context classification is performed.",
            "Human-approved annotations are still required before reporting precision, recall, or F1.",
            "No database, taxonomy mapping, model registry, or model artifact was modified.",
        ],
        "benchmark_compatibility": (
            "The output contains record_id and predicted_required_skills_json columns "
            "accepted by the Phase 6.4 benchmark."
        ),
        "model_trained": False,
        "model_activated": False,
        "database_mutated": False,
        "taxonomy_mappings_changed": False,
    }
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    args = parser.parse_args()
    report = export_predictions(args.input, args.output)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print("THRIVYA Phase 6.5 JD skill candidate baseline export")
    print(f"Input JD rows: {report['input_rows']}")
    print(f"Prediction rows: {report['prediction_rows']}")
    print(f"Candidate skills: {report['candidate_count']['total']}")
    print(f"Ambiguous candidates: {report['ambiguous_candidate_count_total']}")
    print(f"Predictions written: {args.output.resolve()}")
    print(f"Audit report written: {args.report.resolve()}")
    print("Deterministic baseline only; no model was trained or activated.")
    print("No database or taxonomy mappings were modified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
