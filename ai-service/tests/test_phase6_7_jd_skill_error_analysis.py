from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from scripts.phase6_7_jd_skill_error_analysis import build_analysis, compare, parse_skill_json

ANN_COLS = [
    "record_id", "source", "title", "job_description",
    "generated_required_skills_json", "generated_label_quality",
    "human_reviewed_required_skills_json", "review_status",
    "reviewer_id_or_initials", "review_notes",
]
PRED_COLS = [
    "record_id", "predicted_required_skills_json", "model_name",
    "model_version", "matching_method", "candidate_count",
    "ambiguous_candidate_count",
]


def write_csv(path: Path, columns: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def ann(rid="r1", status="APPROVED", human='["Java","SQL"]', reviewer="ST"):
    return {
        "record_id": rid, "source": "sample", "title": "Developer",
        "job_description": "Requires Java and SQL.",
        "generated_required_skills_json": '["Java"]',
        "generated_label_quality": "WEAK",
        "human_reviewed_required_skills_json": human,
        "review_status": status, "reviewer_id_or_initials": reviewer,
        "review_notes": "",
    }


def pred(rid="r1", skills='["Java","Python"]'):
    return {
        "record_id": rid, "predicted_required_skills_json": skills,
        "model_name": "esco_exact_phrase_candidate_baseline",
        "model_version": "v1", "matching_method": "EXACT",
        "candidate_count": "2", "ambiguous_candidate_count": "0",
    }


class Phase67ErrorAnalysisTests(unittest.TestCase):
    def test_parse_deduplicates_case_insensitively(self):
        self.assertEqual(parse_skill_json('["Java"," java "]', "skills", "r1"), ["Java"])

    def test_parse_rejects_invalid_json(self):
        with self.assertRaises(ValueError):
            parse_skill_json("Java", "skills", "r1")

    def test_compare_counts_tp_fp_fn(self):
        result = compare(["Java", "SQL"], ["Java", "Python"])
        self.assertEqual((result["tp"], result["fp"], result["fn"]), (1, 1, 1))
        self.assertEqual(result["false_positive_skills"], ["Python"])
        self.assertEqual(result["false_negative_skills"], ["SQL"])

    def test_no_approved_annotations_does_not_report_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, p = Path(tmp) / "a.csv", Path(tmp) / "p.csv"
            write_csv(a, ANN_COLS, [ann(status="TODO", human="")])
            write_csv(p, PRED_COLS, [pred()])
            report, scored = build_analysis(a, p)
            self.assertEqual(report["status"], "WAITING_FOR_HUMAN_ANNOTATIONS")
            self.assertIsNone(report["evaluation"]["micro"]["f1"])
            self.assertEqual(scored, [])

    def test_approved_annotation_is_evaluated(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, p = Path(tmp) / "a.csv", Path(tmp) / "p.csv"
            write_csv(a, ANN_COLS, [ann()])
            write_csv(p, PRED_COLS, [pred()])
            report, scored = build_analysis(a, p)
            self.assertEqual(report["status"], "EVALUATED")
            self.assertEqual(report["evaluation"]["micro"]["true_positive"], 1)
            self.assertEqual(report["evaluation"]["micro"]["false_positive"], 1)
            self.assertEqual(report["evaluation"]["micro"]["false_negative"], 1)
            self.assertEqual(len(scored), 1)

    def test_unmatched_prediction_reduces_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, p = Path(tmp) / "a.csv", Path(tmp) / "p.csv"
            write_csv(a, ANN_COLS, [ann(), ann("r2")])
            write_csv(p, PRED_COLS, [pred("r1")])
            report, scored = build_analysis(a, p)
            self.assertEqual(report["evaluation"]["prediction_coverage"], 0.5)
            self.assertEqual(len(scored), 1)

    def test_approved_row_requires_reviewer(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, p = Path(tmp) / "a.csv", Path(tmp) / "p.csv"
            write_csv(a, ANN_COLS, [ann(reviewer="")])
            write_csv(p, PRED_COLS, [pred()])
            report, _ = build_analysis(a, p)
            self.assertTrue(report["annotation_audit"]["validation_errors"])

    def test_duplicate_annotation_ids_are_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, p = Path(tmp) / "a.csv", Path(tmp) / "p.csv"
            write_csv(a, ANN_COLS, [ann(), ann()])
            write_csv(p, PRED_COLS, [pred()])
            report, _ = build_analysis(a, p)
            self.assertTrue(report["annotation_audit"]["validation_errors"])

    def test_duplicate_prediction_ids_are_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, p = Path(tmp) / "a.csv", Path(tmp) / "p.csv"
            write_csv(a, ANN_COLS, [ann()])
            write_csv(p, PRED_COLS, [pred(), pred()])
            report, _ = build_analysis(a, p)
            self.assertTrue(report["prediction_audit"]["validation_errors"])

    def test_false_positive_and_negative_frequency_are_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, p = Path(tmp) / "a.csv", Path(tmp) / "p.csv"
            write_csv(a, ANN_COLS, [ann()])
            write_csv(p, PRED_COLS, [pred()])
            report, _ = build_analysis(a, p)
            self.assertEqual(
                report["error_analysis"]["most_common_false_positives"][0]["skill"],
                "Python",
            )
            self.assertEqual(
                report["error_analysis"]["most_common_false_negatives"][0]["skill"],
                "SQL",
            )

    def test_script_does_not_claim_training(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, p = Path(tmp) / "a.csv", Path(tmp) / "p.csv"
            write_csv(a, ANN_COLS, [ann()])
            write_csv(p, PRED_COLS, [pred()])
            report, _ = build_analysis(a, p)
            self.assertFalse(report["safety"]["model_trained"])
            self.assertFalse(report["safety"]["model_activated"])


if __name__ == "__main__":
    unittest.main()
