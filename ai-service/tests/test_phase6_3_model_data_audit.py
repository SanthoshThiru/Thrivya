import json
import tempfile
import unittest
from pathlib import Path

from scripts.phase6_3_model_data_audit import (
    annotation_sample,
    audit_jd_records,
    audit_legacy_jsonl,
    audit_resume_rows,
    parse_skill_labels,
    write_validated_jd_jsonl,
)


class Phase63ModelDataAuditTests(unittest.TestCase):
    def test_resume_audit_detects_unseen_category_and_overlap(self):
        train = [
            {"id": "1", "text": "Java developer", "category": "IT"},
            {"id": "2", "text": "Accountant resume", "category": "FINANCE"},
        ]
        evaluation = [
            {"id": "1", "text": " Java   developer ", "category": "TEACHER"},
            {"id": "3", "text": "Another finance resume", "category": "FINANCE"},
        ]
        result = audit_resume_rows(train, evaluation)
        self.assertEqual(result["evaluation_categories_not_seen_in_training"], ["TEACHER"])
        self.assertEqual(result["evaluation_rows_with_unseen_category"], 1)
        self.assertEqual(result["exact_normalized_text_overlap_between_splits"], 1)
        self.assertEqual(result["id_overlap_between_splits"], 1)
        self.assertEqual(result["status"], "REVIEW_REQUIRED")

    def test_resume_audit_passes_clean_shared_categories(self):
        train = [{"id": "1", "text": "Java developer", "category": "IT"}]
        evaluation = [{"id": "2", "text": "SQL developer", "category": "IT"}]
        result = audit_resume_rows(train, evaluation)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["evaluation_categories_not_seen_in_training"], [])

    def test_parse_skill_labels_handles_list_json_empty_and_malformed(self):
        self.assertEqual(parse_skill_labels(float("nan")), ([], "EMPTY"))
        self.assertEqual(parse_skill_labels(["Python", " SQL "]), (["Python", "SQL"], "LABELED"))
        self.assertEqual(parse_skill_labels('["Java","SQL"]'), (["Java", "SQL"], "LABELED"))
        self.assertEqual(parse_skill_labels("[]"), ([], "EMPTY"))
        self.assertEqual(parse_skill_labels("not-json"), ([], "MALFORMED"))

    def test_jd_audit_marks_weak_labels_and_missing_text(self):
        rows = [
            {"title": "Java Developer", "job_description": "Build Java APIs",
             "source": "source-a", "required_skills": ["Java", "Spring Boot"]},
            {"title": "", "job_description": "", "source": "source-b",
             "required_skills": "[]"},
        ]
        result = audit_jd_records(rows)
        self.assertEqual(result["rows"], 2)
        self.assertEqual(result["rows_with_nonempty_generated_labels"], 1)
        self.assertEqual(result["rows_with_empty_generated_labels"], 1)
        self.assertEqual(result["missing_title_rows"], 1)
        self.assertEqual(result["missing_job_description_rows"], 1)
        self.assertIn("weak/silver", result["generated_label_warning"])

    def test_annotation_sample_is_deterministic_and_has_blank_human_labels(self):
        rows = [
            {"title": f"Role {i}", "job_description": f"Description {i}",
             "source": "source-a", "required_skills": ["Python"]}
            for i in range(12)
        ]
        first = annotation_sample(rows, sample_size=5)
        second = annotation_sample(rows, sample_size=5)
        self.assertEqual([row["record_id"] for row in first],
                         [row["record_id"] for row in second])
        self.assertEqual(len(first), 5)
        self.assertTrue(all(row["review_status"] == "TODO" for row in first))
        self.assertTrue(all(row["human_reviewed_required_skills_json"] == "" for row in first))

    def test_jsonl_writer_escapes_embedded_newlines(self):
        rows = [{
            "title": "Data Scientist",
            "source": "source-a",
            "job_description": "Line one\nLine two",
            "summary": "Summary",
            "required_skills": ["Python"],
        }]
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "clean.jsonl"
            count, malformed = write_validated_jd_jsonl(rows, output)
            lines = output.read_text(encoding="utf-8").splitlines()
            self.assertEqual(count, 1)
            self.assertEqual(malformed, 0)
            self.assertEqual(len(lines), 1)
            record = json.loads(lines[0])
            self.assertEqual(record["job_description"], "Line one\nLine two")
            self.assertEqual(record["label_quality"], "WEAK_SILVER_LABEL")

    def test_legacy_jsonl_audit_counts_malformed_lines(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.jsonl"
            path.write_text('{"ok": true}\nnot-json\n', encoding="utf-8")
            result = audit_legacy_jsonl(path)
            self.assertEqual(result["valid_json_lines"], 1)
            self.assertEqual(result["malformed_physical_lines"], 1)
            self.assertEqual(result["status"], "REVIEW_REQUIRED")


if __name__ == "__main__":
    unittest.main()
