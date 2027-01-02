from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from scripts.phase6_6_annotation_progress import audit_annotations, parse_human_skills


COLUMNS = [
    "record_id", "source", "title", "job_description",
    "generated_required_skills_json", "generated_label_quality",
    "human_reviewed_required_skills_json", "review_status",
    "reviewer_id_or_initials", "review_notes",
]


def write_rows(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def row(record_id="r1", status="TODO", skills="", reviewer=""):
    return {
        "record_id": record_id, "source": "test", "title": "Developer",
        "job_description": "A sample job description.",
        "generated_required_skills_json": '["Java"]',
        "generated_label_quality": "WEAK",
        "human_reviewed_required_skills_json": skills,
        "review_status": status, "reviewer_id_or_initials": reviewer,
        "review_notes": "",
    }


class Phase66AnnotationProgressTests(unittest.TestCase):
    def test_parse_skills_deduplicates_case_insensitively(self):
        self.assertEqual(
            parse_human_skills('["Java", " java ", "Spring  Boot"]', "r1"),
            ["Java", "Spring Boot"],
        )

    def test_parse_skills_rejects_invalid_json(self):
        with self.assertRaises(ValueError):
            parse_human_skills("not-json", "r1")

    def test_parse_skills_rejects_non_array(self):
        with self.assertRaises(ValueError):
            parse_human_skills('{"skill":"Java"}', "r1")

    def test_parse_skills_rejects_blank_values(self):
        with self.assertRaises(ValueError):
            parse_human_skills('["Java", " "]', "r1")

    def test_todo_row_is_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "annotations.csv"
            write_rows(path, [row()])
            report, pending = audit_annotations(path)
            self.assertEqual(report["valid_approved_annotations"], 0)
            self.assertEqual(len(pending), 1)
            self.assertEqual(report["status"], "REVIEW_IN_PROGRESS")

    def test_valid_approved_row_is_counted(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "annotations.csv"
            write_rows(path, [row(status="APPROVED", skills='["Java","SQL"]', reviewer="ST")])
            report, pending = audit_annotations(path)
            self.assertEqual(report["valid_approved_annotations"], 1)
            self.assertEqual(pending, [])
            self.assertEqual(report["status"], "READY_FOR_BENCHMARK")

    def test_approved_without_reviewer_is_invalid_and_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "annotations.csv"
            write_rows(path, [row(status="APPROVED", skills='["Java"]')])
            report, pending = audit_annotations(path)
            self.assertEqual(report["valid_approved_annotations"], 0)
            self.assertTrue(report["validation_errors"])
            self.assertEqual(len(pending), 1)

    def test_approved_with_invalid_json_is_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "annotations.csv"
            write_rows(path, [row(status="APPROVED", skills="Java", reviewer="ST")])
            report, pending = audit_annotations(path)
            self.assertEqual(report["valid_approved_annotations"], 0)
            self.assertEqual(len(pending), 1)

    def test_rejected_row_is_not_in_pending_queue(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "annotations.csv"
            write_rows(path, [row(status="REJECTED", reviewer="ST")])
            report, pending = audit_annotations(path)
            self.assertEqual(report["rejected_annotations"], 1)
            self.assertEqual(pending, [])

    def test_invalid_status_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "annotations.csv"
            write_rows(path, [row(status="DONE")])
            report, pending = audit_annotations(path)
            self.assertTrue(report["validation_errors"])
            self.assertEqual(len(pending), 1)

    def test_duplicate_record_ids_are_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "annotations.csv"
            write_rows(path, [row(), row()])
            report, pending = audit_annotations(path)
            self.assertTrue(any("duplicate record_id" in e for e in report["validation_errors"]))
            self.assertEqual(len(pending), 2)

    def test_report_never_claims_training_or_label_generation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "annotations.csv"
            write_rows(path, [row()])
            report, _ = audit_annotations(path)
            self.assertFalse(report["safety"]["human_labels_generated"])
            self.assertFalse(report["safety"]["model_trained"])
            self.assertFalse(report["safety"]["model_activated"])


if __name__ == "__main__":
    unittest.main()
