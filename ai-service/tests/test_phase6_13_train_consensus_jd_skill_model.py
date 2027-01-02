from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import joblib
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import SGDClassifier
from sklearn.multiclass import OneVsRestClassifier

from scripts.phase6_13_train_consensus_jd_skill_model import (
    choose_canonical_labels,
    load_split,
    train_and_evaluate,
    validate_quality_report,
)


class Phase613ConsensusTrainingTests(unittest.TestCase):
    def build_fixture(self, root: Path):
        data = root / "data"
        data.mkdir()
        report = root / "quality.json"
        report.write_text(json.dumps({
            "status": "AUTOMATED_WEAK_SUPERVISION_DATASET_GENERATED",
            "label_type": "WEAK_SUPERVISION_CONSENSUS; NOT HUMAN_VERIFIED_GROUND_TRUTH",
            "split_counts": {
                "train": {"record_count": 40},
                "validation": {"record_count": 10},
                "test": {"record_count": 10},
            },
        }), encoding="utf-8")
        splits = {
            "train": range(0, 40),
            "validation": range(40, 50),
            "test": range(50, 60),
        }
        for split, indices in splits.items():
            with (data / f"{split}.jsonl").open("w", encoding="utf-8") as handle:
                for index in indices:
                    is_python = index % 2 == 0
                    skill = "Python" if is_python else "SQL"
                    text = (
                        "Python pandas machine learning analytics "
                        if is_python else "SQL database queries reporting "
                    ) + f"job description record {index}"
                    handle.write(json.dumps({
                        "record_id": f"jd-{index}",
                        "title": "Data role",
                        "source": "fixture",
                        "text": text,
                        "skills": [skill, skill.lower()],
                        "label_quality": "WEAK_SUPERVISION_CONSENSUS_NOT_HUMAN_VERIFIED",
                    }) + "\n")

        # Build a small Phase 6.9-compatible baseline artifact.
        old_train = [json.loads(line) for line in (data / "train.jsonl").read_text().splitlines()]
        old_classes = ["Python", "SQL"]
        y = [[int(any(s.casefold() == c.casefold() for s in r["skills"])) for c in old_classes] for r in old_train]
        vectorizer = TfidfVectorizer(ngram_range=(1, 2), min_df=1)
        x = vectorizer.fit_transform([r["text"] for r in old_train])
        classifier = OneVsRestClassifier(SGDClassifier(loss="log_loss", random_state=42, max_iter=1000, tol=1e-3))
        classifier.fit(x, y)
        old_artifact = root / "phase69.joblib"
        joblib.dump({
            "vectorizer": vectorizer,
            "classifier": classifier,
            "classes": old_classes,
            "threshold": 0.4,
        }, old_artifact)
        return data, report, old_artifact

    def test_case_only_label_variants_are_collapsed(self):
        rows = [{"skills": ["Python", "python", "PYTHON", "SQL"]}]
        classes, counts = choose_canonical_labels(rows, 1)
        self.assertEqual(len(classes), 2)
        self.assertEqual({x.casefold() for x in classes}, {"python", "sql"})
        self.assertEqual(counts["python"], 1)

    def test_quality_report_requires_weak_supervision_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "quality.json"
            path.write_text(json.dumps({
                "status": "AUTOMATED_WEAK_SUPERVISION_DATASET_GENERATED",
                "label_type": "HUMAN_VERIFIED",
            }), encoding="utf-8")
            with self.assertRaises(ValueError):
                validate_quality_report(path)

    def test_loader_rejects_wrong_label_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "train.jsonl"
            path.write_text(json.dumps({
                "record_id": "x", "text": "Python job", "skills": ["Python"],
                "label_quality": "HUMAN_VERIFIED",
            }) + "\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_split(path)

    def test_training_and_comparison_generate_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data, quality, old_artifact = self.build_fixture(root)
            artifact = root / "new.joblib"
            report = root / "metrics.json"
            predictions = root / "predictions.csv"
            comparison = root / "comparison.csv"
            result = train_and_evaluate(
                data_dir=data,
                quality_report_path=quality,
                old_artifact_path=old_artifact,
                artifact_path=artifact,
                report_path=report,
                predictions_path=predictions,
                comparison_path=comparison,
                min_label_frequency=2,
                max_features=1000,
            )
            self.assertEqual(
                result["status"],
                "EXPERIMENTAL_MODEL_TRAINED_AND_COMPARED_ON_WEAK_SUPERVISION_LABELS",
            )
            self.assertTrue(all(p.exists() for p in (artifact, report, predictions, comparison)))
            self.assertEqual(result["dataset"]["split_counts"]["test"], 10)
            self.assertEqual(result["comparison"]["test_records_shared"], 10)
            self.assertFalse(result["deployment"]["activated"])
            self.assertIn("NOT HUMAN_VERIFIED", result["label_type"])

    def test_existing_outputs_are_not_overwritten_without_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data, quality, old_artifact = self.build_fixture(root)
            artifact = root / "new.joblib"
            report = root / "metrics.json"
            predictions = root / "predictions.csv"
            comparison = root / "comparison.csv"
            kwargs = dict(
                data_dir=data, quality_report_path=quality, old_artifact_path=old_artifact,
                artifact_path=artifact, report_path=report, predictions_path=predictions,
                comparison_path=comparison, min_label_frequency=2, max_features=1000,
            )
            train_and_evaluate(**kwargs)
            with self.assertRaises(FileExistsError):
                train_and_evaluate(**kwargs)


if __name__ == "__main__":
    unittest.main()
