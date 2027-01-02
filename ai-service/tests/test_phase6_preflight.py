import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import phase6_preflight as preflight


class Phase6PreflightTests(unittest.TestCase):
    def test_normalize_text_collapses_whitespace_and_case(self):
        self.assertEqual(
            preflight.normalize_text("  Java   SPRING Boot "),
            "java spring boot",
        )

    def test_csv_audit_detects_duplicate_text(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "sample.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(
                    handle, fieldnames=["id", "text", "category"]
                )
                writer.writeheader()
                writer.writerow({"id": "1", "text": "Java developer", "category": "IT"})
                writer.writerow({"id": "2", "text": " java   developer ", "category": "IT"})

            with patch.object(preflight, "AI_ROOT", root):
                result = preflight.csv_audit(
                    "sample.csv",
                    required_columns=("id", "text", "category"),
                    unique_column="id",
                    text_column="text",
                )

            self.assertEqual(result["rows"], 2)
            self.assertEqual(result["duplicate_id"], 0)
            self.assertEqual(result["duplicate_text"], 1)
            self.assertEqual(result["status"], "PASS")

    def test_resume_split_reports_unseen_labels(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, rows in (
                ("train.csv", [
                    {"id": "1", "text": "java developer", "category": "IT"},
                    {"id": "2", "text": "accountant", "category": "FINANCE"},
                ]),
                ("eval.csv", [
                    {"id": "3", "text": "teacher", "category": "TEACHER"},
                    {"id": "4", "text": "java engineer", "category": "IT"},
                ]),
            ):
                with (root / name).open("w", encoding="utf-8", newline="") as handle:
                    writer = csv.DictWriter(handle, fieldnames=["id", "text", "category"])
                    writer.writeheader()
                    writer.writerows(rows)

            with patch.object(preflight, "AI_ROOT", root):
                result = preflight.audit_resume_split(
                    {"path": "train.csv"}, {"path": "eval.csv"}
                )

            self.assertEqual(result["evaluation_categories_not_seen_in_training"], ["TEACHER"])
            self.assertEqual(result["evaluation_rows_with_unseen_category"], 1)
            self.assertEqual(result["status"], "REVIEW_REQUIRED")


if __name__ == "__main__":
    unittest.main()
