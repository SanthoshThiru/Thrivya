from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from scripts.phase6_10_compare_jd_skill_models import (
    compare_models, build_esco_phrase_lookup, match_esco_phrases,
)


class FakeVectorizer:
    def transform(self, texts):
        return texts


class FakeClassifier:
    def predict_proba(self, texts):
        return np.asarray([[0.9, 0.8, 0.1], [0.1, 0.8, 0.9]], dtype=float)


class Phase610ComparisonTests(unittest.TestCase):
    def fixture(self, root: Path):
        data = root / "data"
        data.mkdir()
        (data / "test.jsonl").write_text(
            json.dumps({"record_id": "r1", "title": "Python Engineer", "text": "Python backend role", "skills": ["Python", "SQL"], "label_quality": "WEAK_SILVER_LABEL"}) + "\n" +
            json.dumps({"record_id": "r2", "title": "Java Engineer", "text": "Java services role", "skills": ["Java", "SQL"], "label_quality": "WEAK_SILVER_LABEL"}) + "\n",
            encoding="utf-8",
        )
        pred = root / "phase69.csv"
        with pred.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=["record_id", "silver_label_skills_in_model_vocabulary", "predicted_skills"])
            writer.writeheader()
            writer.writerow({"record_id": "r1", "silver_label_skills_in_model_vocabulary": json.dumps(["Python", "SQL"]), "predicted_skills": json.dumps(["Python"])})
            writer.writerow({"record_id": "r2", "silver_label_skills_in_model_vocabulary": json.dumps(["Java", "SQL"]), "predicted_skills": json.dumps(["Java", "SQL"])})
        esco = root / "esco_skills.csv"
        esco.write_text("source_id,canonical_label,aliases\n1,Python (computer programming),Python|Python language\n2,SQL,Structured Query Language\n3,Java,Java language\n", encoding="utf-8")
        artifact = root / "model.joblib"
        artifact.write_bytes(b"fixture")
        model = {"phase": "6.9", "label_type": "weak/silver; NOT human-verified", "vectorizer": FakeVectorizer(), "classifier": FakeClassifier(), "classes": ["Python", "SQL", "Java"], "threshold": 0.5}
        return data, pred, artifact, esco, model

    def test_esco_alias_phrase_matches_exactly(self):
        with tempfile.TemporaryDirectory() as tmp:
            esco = Path(tmp) / "esco.csv"
            esco.write_text("source_id,canonical_label,aliases\n1,Python (computer programming),Python|Python language\n", encoding="utf-8")
            lookup = build_esco_phrase_lookup(["Python"], esco)
            mapped = match_esco_phrases("We use Python language for backend systems", lookup)
            self.assertEqual(mapped, {"Python"})
            self.assertEqual(match_esco_phrases("We use pythons for backend systems", lookup), set())

    def test_comparison_uses_same_test_ids_and_writes_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data, pred, artifact, esco, model = self.fixture(root)
            report_path, per_label, comparison = root / "report.json", root / "labels.csv", root / "preds.csv"
            with patch("scripts.phase6_10_compare_jd_skill_models.joblib.load", return_value=model):
                result = compare_models(data, pred, artifact, report_path, per_label, comparison, esco)
            self.assertEqual(result["test_record_count"], 2)
            self.assertEqual(result["shared_skill_vocabulary_count"], 3)
            self.assertTrue(report_path.exists())
            self.assertTrue(per_label.exists())
            self.assertTrue(comparison.exists())
            self.assertEqual(result["status"], "COMPARISON_COMPLETED_ON_SHARED_SILVER_TEST_SET")

    def test_mismatched_prediction_ids_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data, pred, artifact, esco, model = self.fixture(root)
            pred.write_text("record_id,silver_label_skills_in_model_vocabulary,predicted_skills\nr1,[],[]\n", encoding="utf-8")
            with patch("scripts.phase6_10_compare_jd_skill_models.joblib.load", return_value=model):
                with self.assertRaises(ValueError):
                    compare_models(data, pred, artifact, root / "r.json", root / "l.csv", root / "p.csv", esco)

    def test_existing_outputs_are_not_overwritten_without_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data, pred, artifact, esco, model = self.fixture(root)
            report_path, per_label, comparison = root / "report.json", root / "labels.csv", root / "preds.csv"
            with patch("scripts.phase6_10_compare_jd_skill_models.joblib.load", return_value=model):
                compare_models(data, pred, artifact, report_path, per_label, comparison, esco)
                with self.assertRaises(FileExistsError):
                    compare_models(data, pred, artifact, report_path, per_label, comparison, esco)


if __name__ == "__main__":
    unittest.main()
