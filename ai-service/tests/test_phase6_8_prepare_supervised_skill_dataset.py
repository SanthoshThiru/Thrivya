from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from scripts.phase6_8_prepare_supervised_skill_dataset import prepare_dataset, split_grouped_records


FIELDS = [
    "record_id", "source", "title", "job_description",
    "generated_required_skills_json", "generated_label_quality",
    "human_reviewed_required_skills_json", "review_status",
    "reviewer_id_or_initials", "review_notes",
]


def make_row(index: int, *, status: str = "APPROVED", skills: str | None = None,
             text: str | None = None, reviewer: str = "RV") -> dict[str, str]:
    return {
        "record_id": f"jd-{index:03d}",
        "source": "fixture",
        "title": f"Role {index}",
        "job_description": text or f"Unique job description number {index}. Requires Java and SQL.",
        "generated_required_skills_json": '["Java"]',
        "generated_label_quality": "WEAK",
        "human_reviewed_required_skills_json": skills or '["Java", "SQL"]',
        "review_status": status,
        "reviewer_id_or_initials": reviewer,
        "review_notes": "",
    }


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


class Phase68DatasetPreparationTests(unittest.TestCase):
    def test_zero_approved_rows_is_blocked_and_exports_no_dataset(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, report, output = root / "a.csv", root / "report.json", root / "out"
            write_csv(source, [make_row(i, status="TODO") for i in range(10)])
            result = prepare_dataset(source, report, output)
            self.assertEqual(result["status"], "BLOCKED_PENDING_HUMAN_DATA_OR_VALIDATION")
            self.assertIn("INSUFFICIENT_APPROVED_ANNOTATIONS", result["blockers"])
            self.assertFalse(output.exists())
            self.assertTrue(report.exists())

    def test_sufficient_approved_rows_create_three_splits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, report, output = root / "a.csv", root / "report.json", root / "out"
            rows = [
                make_row(i, skills=json.dumps([f"Skill-{i % 7}", "SQL"]))
                for i in range(60)
            ]
            write_csv(source, rows)
            result = prepare_dataset(source, report, output)
            self.assertEqual(result["status"], "DATASET_PREPARED_FOR_EXPERIMENTAL_TRAINING")
            self.assertEqual(sum(result["split_counts"].values()), 60)
            for name in ("train", "validation", "test", "dataset_manifest"):
                self.assertTrue((output / f"{name}.jsonl").exists() if name != "dataset_manifest"
                                else (output / "dataset_manifest.json").exists())

    def test_duplicate_job_text_is_kept_in_one_split(self):
        records = [
            {"record_id": "a", "text": "same job text", "skills": ["Java"]},
            {"record_id": "b", "text": "same job text", "skills": ["SQL"]},
        ] + [
            {"record_id": f"x{i}", "text": f"different job text {i}", "skills": ["Python"]}
            for i in range(30)
        ]
        splits = split_grouped_records(records, seed=7)
        locations = {}
        for split_name, split_rows in splits.items():
            for record in split_rows:
                locations[record["record_id"]] = split_name
        self.assertEqual(locations["a"], locations["b"])

    def test_invalid_approved_json_blocks_dataset(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, report, output = root / "a.csv", root / "report.json", root / "out"
            rows = [make_row(i) for i in range(60)]
            rows[0]["human_reviewed_required_skills_json"] = "not-json"
            write_csv(source, rows)
            result = prepare_dataset(source, report, output)
            self.assertIn("ANNOTATION_VALIDATION_ERRORS", result["blockers"])
            self.assertFalse(output.exists())

    def test_missing_reviewer_blocks_dataset(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, report, output = root / "a.csv", root / "report.json", root / "out"
            rows = [make_row(i) for i in range(60)]
            rows[0]["reviewer_id_or_initials"] = ""
            write_csv(source, rows)
            result = prepare_dataset(source, report, output)
            self.assertTrue(result["validation_errors"])
            self.assertFalse(output.exists())

    def test_too_few_distinct_skills_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, report, output = root / "a.csv", root / "report.json", root / "out"
            write_csv(source, [make_row(i, skills='["Java"]') for i in range(60)])
            result = prepare_dataset(source, report, output)
            self.assertIn("INSUFFICIENT_DISTINCT_SKILLS", result["blockers"])
            self.assertFalse(output.exists())

    def test_too_few_unique_documents_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, report, output = root / "a.csv", root / "report.json", root / "out"
            write_csv(source, [make_row(i, text="same exact JD") for i in range(60)])
            result = prepare_dataset(source, report, output)
            self.assertIn("INSUFFICIENT_UNIQUE_JOB_DESCRIPTIONS", result["blockers"])
            self.assertFalse(output.exists())

    def test_duplicate_record_ids_are_validation_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, report, output = root / "a.csv", root / "report.json", root / "out"
            rows = [make_row(i) for i in range(60)]
            rows[1]["record_id"] = rows[0]["record_id"]
            write_csv(source, rows)
            result = prepare_dataset(source, report, output)
            self.assertIn("ANNOTATION_VALIDATION_ERRORS", result["blockers"])
            self.assertFalse(output.exists())

    def test_split_is_deterministic(self):
        records = [
            {"record_id": str(i), "text": f"JD {i}", "skills": ["Java"]}
            for i in range(40)
        ]
        first = split_grouped_records(records, 42)
        second = split_grouped_records(records, 42)
        self.assertEqual(
            {key: [r["record_id"] for r in value] for key, value in first.items()},
            {key: [r["record_id"] for r in value] for key, value in second.items()},
        )

    def test_output_directory_is_not_overwritten_without_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, report, output = root / "a.csv", root / "report.json", root / "out"
            write_csv(source, [make_row(i, skills=json.dumps([f"Skill-{i % 7}", "SQL"]))
                               for i in range(60)])
            prepare_dataset(source, report, output)
            with self.assertRaises(FileExistsError):
                prepare_dataset(source, report, output)

    def test_non_approved_rows_are_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, report, output = root / "a.csv", root / "report.json", root / "out"
            rows = [make_row(i, skills=json.dumps([f"Skill-{i % 7}", "SQL"]))
                    for i in range(60)]
            rows[0]["review_status"] = "TODO"
            write_csv(source, rows)
            result = prepare_dataset(source, report, output, minimum_approved=60)
            self.assertEqual(result["approved_annotation_rows"], 59)
            self.assertIn("INSUFFICIENT_APPROVED_ANNOTATIONS", result["blockers"])

    def test_report_explicitly_states_no_model_training(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, report, output = root / "a.csv", root / "report.json", root / "out"
            write_csv(source, [make_row(i, status="TODO") for i in range(10)])
            result = prepare_dataset(source, report, output)
            self.assertFalse(result["safety"]["model_trained"])
            self.assertFalse(result["safety"]["model_activated"])


if __name__ == "__main__":
    unittest.main()
