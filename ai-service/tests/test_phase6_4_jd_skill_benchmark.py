from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from scripts.phase6_4_jd_skill_benchmark import (
    aggregate,
    build_benchmark,
    counts,
    load_approved_annotations,
    parse_skill_list,
)


def write_csv(path: Path, rows: list[dict[str, str]], columns: list[str]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


class Phase64BenchmarkTests(unittest.TestCase):
    def test_parse_skill_list_deduplicates_case_insensitively(self):
        self.assertEqual(
            parse_skill_list('["Java", " java ", "Spring Boot"]', "skills"),
            ["Java", "Spring Boot"],
        )

    def test_parse_skill_list_rejects_non_array(self):
        with self.assertRaises(ValueError):
            parse_skill_list('{"skill": "Java"}', "skills")

    def test_counts_exact_normalized_skill_matching(self):
        result = counts(["Java", "Spring Boot"], ["java", "SQL"])
        self.assertEqual(result["true_positive"], 1)
        self.assertEqual(result["false_positive"], 1)
        self.assertEqual(result["false_negative"], 1)
        self.assertEqual(result["f1"], 0.5)

    def test_aggregate_returns_micro_and_macro_metrics(self):
        result = aggregate(
            [
                {"gold": ["Java"], "pred": ["Java"]},
                {"gold": ["Python"], "pred": ["SQL"]},
            ],
            "gold", "pred",
        )
        self.assertEqual(result["evaluated_records"], 2)
        self.assertEqual(result["micro"]["f1"], 0.5)
        self.assertEqual(result["macro"]["f1"], 0.5)

    def test_only_approved_rows_with_reviewer_are_ground_truth(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "annotations.csv"
            columns = [
                "record_id", "title", "source",
                "generated_required_skills_json",
                "human_reviewed_required_skills_json",
                "review_status", "reviewer_id_or_initials",
            ]
            write_csv(path, [
                {
                    "record_id": "a", "title": "Java Dev", "source": "x",
                    "generated_required_skills_json": '["Java"]',
                    "human_reviewed_required_skills_json": '["Java", "SQL"]',
                    "review_status": "APPROVED", "reviewer_id_or_initials": "ST",
                },
                {
                    "record_id": "b", "title": "Python Dev", "source": "y",
                    "generated_required_skills_json": '["Python"]',
                    "human_reviewed_required_skills_json": "",
                    "review_status": "TODO", "reviewer_id_or_initials": "",
                },
            ], columns)
            approved, audit = load_approved_annotations(path)
            self.assertEqual(len(approved), 1)
            self.assertEqual(approved[0]["human"], ["Java", "SQL"])
            self.assertEqual(audit["review_status_counts"]["TODO"], 1)

    def test_approved_row_without_reviewer_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "annotations.csv"
            columns = [
                "record_id", "generated_required_skills_json",
                "human_reviewed_required_skills_json", "review_status",
                "reviewer_id_or_initials",
            ]
            write_csv(path, [{
                "record_id": "a",
                "generated_required_skills_json": '["Java"]',
                "human_reviewed_required_skills_json": '["Java"]',
                "review_status": "APPROVED",
                "reviewer_id_or_initials": "",
            }], columns)
            approved, audit = load_approved_annotations(path)
            self.assertEqual(approved, [])
            self.assertEqual(len(audit["validation_errors"]), 1)

    def test_no_approved_annotations_produces_waiting_status(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "annotations.csv"
            columns = [
                "record_id", "title", "source",
                "generated_required_skills_json",
                "human_reviewed_required_skills_json",
                "review_status", "reviewer_id_or_initials",
            ]
            write_csv(path, [{
                "record_id": "a", "title": "Java Dev", "source": "x",
                "generated_required_skills_json": '["Java"]',
                "human_reviewed_required_skills_json": "",
                "review_status": "TODO", "reviewer_id_or_initials": "",
            }], columns)
            report, scored = build_benchmark(path)
            self.assertEqual(
                report["weak_label_baseline"]["status"],
                "WAITING_FOR_HUMAN_ANNOTATIONS",
            )
            self.assertEqual(scored, [])

    def test_model_predictions_are_compared_only_for_approved_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            annotations = root / "annotations.csv"
            predictions = root / "predictions.csv"
            annotation_columns = [
                "record_id", "title", "source",
                "generated_required_skills_json",
                "human_reviewed_required_skills_json",
                "review_status", "reviewer_id_or_initials",
            ]
            write_csv(annotations, [{
                "record_id": "a", "title": "Java Dev", "source": "x",
                "generated_required_skills_json": '["Java"]',
                "human_reviewed_required_skills_json": '["Java", "SQL"]',
                "review_status": "APPROVED", "reviewer_id_or_initials": "ST",
            }], annotation_columns)
            write_csv(predictions, [{
                "record_id": "a",
                "predicted_required_skills_json": '["Java", "SQL"]',
                "model_name": "test-model",
                "model_version": "1",
            }], [
                "record_id", "predicted_required_skills_json",
                "model_name", "model_version",
            ])
            report, scored = build_benchmark(annotations, predictions)
            self.assertEqual(report["model_evaluation"]["status"], "EVALUATED")
            self.assertEqual(report["model_evaluation"]["micro"]["f1"], 1.0)
            self.assertEqual(scored[0]["model_f1"], 1.0)

    def test_report_does_not_claim_training_or_activation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "annotations.csv"
            columns = [
                "record_id", "title", "source",
                "generated_required_skills_json",
                "human_reviewed_required_skills_json",
                "review_status", "reviewer_id_or_initials",
            ]
            write_csv(path, [{
                "record_id": "a", "title": "Java Dev", "source": "x",
                "generated_required_skills_json": '["Java"]',
                "human_reviewed_required_skills_json": '["Java"]',
                "review_status": "APPROVED", "reviewer_id_or_initials": "ST",
            }], columns)
            report, _ = build_benchmark(path)
            self.assertFalse(report["safety"]["model_trained"])
            self.assertFalse(report["safety"]["model_activated"])
            self.assertFalse(report["safety"]["database_mutated"])


if __name__ == "__main__":
    unittest.main()
