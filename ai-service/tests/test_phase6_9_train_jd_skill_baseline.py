from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts.phase6_9_train_jd_skill_baseline import (
    load_split, train_and_evaluate, validate_manifest,
)


class Phase69TrainingTests(unittest.TestCase):
    def build_dataset(self, root: Path, count: int = 60) -> Path:
        data = root / "data"
        data.mkdir()
        (data / "dataset_manifest.json").write_text(json.dumps({
            "label_type": "weak/silver document-level labels; NOT human-verified ground truth"
        }), encoding="utf-8")
        for split, indices in {
            "train": range(0, 42), "validation": range(42, 51), "test": range(51, 60)
        }.items():
            with (data / f"{split}.jsonl").open("w", encoding="utf-8") as handle:
                for index in indices:
                    skills = ["Python", "SQL"] if index % 2 == 0 else ["Java", "Docker"]
                    text = (
                        "Python pandas SQL analytics data pipelines " if index % 2 == 0
                        else "Java Spring Boot Docker backend services "
                    ) + f"unique document number {index}"
                    handle.write(json.dumps({
                        "record_id": f"r{index}", "title": "Test role", "source": "fixture",
                        "text": text, "skills": skills,
                        "label_quality": "WEAK_SILVER_LABEL",
                    }) + "\n")
        return data

    def test_manifest_requires_explicit_silver_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manifest.json"
            path.write_text(json.dumps({"label_type": "human verified"}), encoding="utf-8")
            with self.assertRaises(ValueError):
                validate_manifest(path)

    def test_loader_rejects_non_silver_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "train.jsonl"
            path.write_text(json.dumps({
                "record_id": "1", "text": "some job", "skills": ["Python"],
                "label_quality": "HUMAN_VERIFIED",
            }) + "\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_split(path)

    def test_training_creates_artifact_report_and_predictions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = self.build_dataset(root)
            artifact, report, predictions = root / "model.joblib", root / "metrics.json", root / "pred.csv"
            result = train_and_evaluate(
                data_dir=data, artifact_path=artifact, report_path=report,
                predictions_path=predictions, min_label_frequency=2, max_features=1000,
            )
            self.assertEqual(result["status"], "EXPERIMENTAL_MODEL_TRAINED_AND_EVALUATED_ON_SILVER_LABELS")
            self.assertTrue(artifact.exists())
            self.assertTrue(report.exists())
            self.assertTrue(predictions.exists())
            self.assertIn("NOT human-verified", result["label_type"])
            self.assertFalse(result["deployment"]["activated"])

    def test_existing_outputs_are_not_overwritten_without_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = self.build_dataset(root)
            artifact, report, predictions = root / "model.joblib", root / "metrics.json", root / "pred.csv"
            train_and_evaluate(data, artifact, report, predictions, min_label_frequency=2, max_features=1000)
            with self.assertRaises(FileExistsError):
                train_and_evaluate(data, artifact, report, predictions, min_label_frequency=2, max_features=1000)


if __name__ == "__main__":
    unittest.main()
