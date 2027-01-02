from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts.phase6_13_train_consensus_jd_skill_model import train_and_evaluate
from scripts.phase6_14_model_error_robustness_release_gates import analyze


class Phase614DiagnosticsTests(unittest.TestCase):
    def build_fixture(self, root: Path):
        data = root / "data"
        data.mkdir()
        quality = root / "quality.json"
        quality.write_text(json.dumps({
            "status": "AUTOMATED_WEAK_SUPERVISION_DATASET_GENERATED",
            "label_type": "WEAK_SUPERVISION_CONSENSUS; NOT HUMAN_VERIFIED_GROUND_TRUTH",
            "split_counts": {
                "train": {"record_count": 40},
                "validation": {"record_count": 10},
                "test": {"record_count": 10},
            },
        }), encoding="utf-8")
        for split, indices in {
            "train": range(0, 40),
            "validation": range(40, 50),
            "test": range(50, 60),
        }.items():
            with (data / f"{split}.jsonl").open("w", encoding="utf-8") as handle:
                for index in indices:
                    skill = "Python" if index % 2 == 0 else "SQL"
                    text = ("Python pandas machine learning analytics " if skill == "Python"
                            else "SQL database queries reporting ") + f"job description record {index}"
                    handle.write(json.dumps({
                        "record_id": f"jd-{index}", "title": "Data role",
                        "text": text, "skills": [skill],
                        "label_quality": "WEAK_SUPERVISION_CONSENSUS_NOT_HUMAN_VERIFIED",
                    }) + "\n")

        # A small baseline model is sufficient to exercise Phase 6.13's fixture training.
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.linear_model import SGDClassifier
        from sklearn.multiclass import OneVsRestClassifier
        import joblib
        train_rows = [json.loads(x) for x in (data / "train.jsonl").read_text().splitlines()]
        old_classes = ["Python", "SQL"]
        y = [[int(c in r["skills"]) for c in old_classes] for r in train_rows]
        vectorizer = TfidfVectorizer(ngram_range=(1, 2), min_df=1)
        x = vectorizer.fit_transform([r["text"] for r in train_rows])
        classifier = OneVsRestClassifier(SGDClassifier(loss="log_loss", random_state=42, max_iter=1000, tol=1e-3))
        classifier.fit(x, y)
        old_artifact = root / "phase69.joblib"
        joblib.dump({"vectorizer": vectorizer, "classifier": classifier, "classes": old_classes, "threshold": 0.4}, old_artifact)

        phase613_artifact = root / "phase613.joblib"
        phase613_report = root / "phase613.json"
        predictions = root / "phase613_predictions.csv"
        comparison = root / "phase613_comparison.csv"
        train_and_evaluate(
            data_dir=data, quality_report_path=quality, old_artifact_path=old_artifact,
            artifact_path=phase613_artifact, report_path=phase613_report,
            predictions_path=predictions, comparison_path=comparison,
            min_label_frequency=2, max_features=1000,
        )
        return data, quality, phase613_artifact, phase613_report, predictions

    def test_diagnostics_generate_outputs_and_block_release_on_weak_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data, quality, artifact, phase613_report, predictions = self.build_fixture(root)
            report_path, label_csv, record_csv = (root / "diagnostics.json", root / "labels.csv", root / "records.csv")
            result = analyze(
                data_dir=data, quality_report_path=quality, artifact_path=artifact,
                phase613_report_path=phase613_report, predictions_path=predictions,
                report_path=report_path, label_csv_path=label_csv, record_csv_path=record_csv,
            )
            self.assertEqual(result["status"], "DIAGNOSTICS_COMPLETED_RELEASE_BLOCKED")
            self.assertTrue(all(p.is_file() for p in (report_path, label_csv, record_csv)))
            self.assertFalse(result["deployment"]["activated"])
            self.assertIn("independent_human_ground_truth_available", result["blocked_gates"])

    def test_rejects_prediction_id_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data, quality, artifact, phase613_report, predictions = self.build_fixture(root)
            predictions.write_text("record_id,title,weak_consensus_labels_in_model_vocabulary,phase6_13_predicted_skills\nwrong,Role,[],[]\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                analyze(
                    data_dir=data, quality_report_path=quality, artifact_path=artifact,
                    phase613_report_path=phase613_report, predictions_path=predictions,
                    report_path=root / "out.json", label_csv_path=root / "labels.csv",
                    record_csv_path=root / "records.csv",
                )

    def test_rejects_modified_or_inconsistent_saved_predictions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data, quality, artifact, phase613_report, predictions = self.build_fixture(root)
            import csv
            with predictions.open("r", encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
                fieldnames = list(rows[0].keys())
            rows[0]["phase6_13_predicted_skills"] = json.dumps(["CORRUPTED_LABEL"])
            with predictions.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(rows)
            with self.assertRaises(ValueError):
                analyze(
                    data_dir=data, quality_report_path=quality, artifact_path=artifact,
                    phase613_report_path=phase613_report, predictions_path=predictions,
                    report_path=root / "out.json", label_csv_path=root / "labels.csv",
                    record_csv_path=root / "records.csv",
                )

    def test_refuses_to_overwrite_outputs_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data, quality, artifact, phase613_report, predictions = self.build_fixture(root)
            report_path = root / "out.json"
            report_path.write_text("keep", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                analyze(
                    data_dir=data, quality_report_path=quality, artifact_path=artifact,
                    phase613_report_path=phase613_report, predictions_path=predictions,
                    report_path=report_path, label_csv_path=root / "labels.csv",
                    record_csv_path=root / "records.csv",
                )

    def test_rejects_human_label_claim_in_model_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data, quality, artifact, phase613_report, predictions = self.build_fixture(root)
            import joblib
            model = joblib.load(artifact)
            model["label_type"] = "HUMAN_VERIFIED"
            joblib.dump(model, artifact)
            with self.assertRaises(ValueError):
                analyze(
                    data_dir=data, quality_report_path=quality, artifact_path=artifact,
                    phase613_report_path=phase613_report, predictions_path=predictions,
                    report_path=root / "out.json", label_csv_path=root / "labels.csv",
                    record_csv_path=root / "records.csv",
                )


if __name__ == "__main__":
    unittest.main()
