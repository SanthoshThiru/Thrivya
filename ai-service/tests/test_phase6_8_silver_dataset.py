from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts.phase6_8_prepare_supervised_skill_dataset import (
    load_silver_records,
    prepare_silver_dataset,
)


class Phase68SilverDatasetTests(unittest.TestCase):
    def make_jsonl(self, path: Path, count: int = 36) -> None:
        with path.open("w", encoding="utf-8") as handle:
            for index in range(count):
                row = {
                    "title": f"Role {index}",
                    "source": "fixture-source",
                    "job_description": f"Unique job description {index}. Build software systems.",
                    "summary": "Example summary",
                    "required_skills_json": json.dumps([f"Skill {index % 7}", "SQL"]),
                    "label_quality": "WEAK_SILVER_LABEL",
                }
                handle.write(json.dumps(row) + "\n")

    def test_silver_records_are_loaded_with_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.jsonl"
            self.make_jsonl(source, 4)
            records, errors, meta = load_silver_records(source)
            self.assertEqual(len(records), 4)
            self.assertFalse(errors)
            self.assertEqual(records[0]["label_quality"], "WEAK_SILVER_LABEL")
            self.assertIn("not human-verified", records[0]["label_provenance"])
            self.assertEqual(meta["source_counts"]["fixture-source"], 4)

    def test_esco_exact_alias_is_normalized_but_unmatched_label_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, esco = root / "source.jsonl", root / "esco_skills.csv"
            row = {
                "title": "Backend Engineer", "source": "fixture",
                "job_description": "Build backend services with JS and an internal tool.",
                "required_skills_json": json.dumps(["JS", "Internal Tool X"]),
                "label_quality": "WEAK_SILVER_LABEL",
            }
            source.write_text(json.dumps(row) + "\n", encoding="utf-8")
            esco.write_text(
                "source_id,canonical_label,aliases\n"
                '"esco:1","JavaScript","JS|Java Script"\n',
                encoding="utf-8",
            )
            records, errors, meta = load_silver_records(source, esco)
            self.assertFalse(errors)
            self.assertEqual(records[0]["esco_mapped_skills"], ["JavaScript"])
            self.assertEqual(records[0]["unmapped_source_skills"], ["Internal Tool X"])
            self.assertEqual(meta["esco_mapping"]["unique_source_labels_with_exact_esco_match"], 1)

    def test_valid_silver_data_creates_three_splits_and_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, report, output = root / "source.jsonl", root / "report.json", root / "out"
            self.make_jsonl(source, 60)
            result = prepare_silver_dataset(source, report, output)
            self.assertEqual(result["status"], "SILVER_DATASET_PREPARED_FOR_EXPERIMENTAL_TRAINING")
            self.assertEqual(sum(result["split_counts"].values()), 60)
            manifest = json.loads((output / "dataset_manifest.json").read_text())
            self.assertIn("NOT human-verified", manifest["label_type"])
            self.assertFalse(result["safety"]["labels_are_human_verified"])
            for name in ("train", "validation", "test"):
                self.assertTrue((output / f"{name}.jsonl").exists())

    def test_invalid_silver_json_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, report, output = root / "source.jsonl", root / "report.json", root / "out"
            self.make_jsonl(source, 60)
            rows = source.read_text().splitlines()
            bad = json.loads(rows[0]); bad["required_skills_json"] = "not-json"
            rows[0] = json.dumps(bad); source.write_text("\n".join(rows) + "\n")
            result = prepare_silver_dataset(source, report, output)
            self.assertEqual(result["status"], "BLOCKED_SILVER_DATA_VALIDATION")
            self.assertIn("SILVER_DATA_VALIDATION_ERRORS", result["blockers"])
            self.assertFalse(output.exists())

    def test_empty_skill_array_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.jsonl"
            self.make_jsonl(source, 1)
            row = json.loads(source.read_text().splitlines()[0])
            row["required_skills_json"] = "[]"
            source.write_text(json.dumps(row) + "\n")
            records, errors, _ = load_silver_records(source)
            self.assertEqual(records, [])
            self.assertTrue(errors)

    def test_output_is_not_overwritten_without_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, report, output = root / "source.jsonl", root / "report.json", root / "out"
            self.make_jsonl(source, 60)
            prepare_silver_dataset(source, report, output)
            with self.assertRaises(FileExistsError):
                prepare_silver_dataset(source, report, output)


if __name__ == "__main__":
    unittest.main()
