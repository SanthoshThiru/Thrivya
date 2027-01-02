import csv
import json
from pathlib import Path

import pytest

from scripts.phase6_12_generate_weak_supervision_dataset import (
    build_jobspiq_lookup,
    build_taxonomy_lookup,
    generate_dataset,
    label_record,
    normalize_phrase,
)


def test_normalize_phrase_is_case_and_punctuation_insensitive():
    assert normalize_phrase("Postgre SQL") == "postgre sql"
    assert normalize_phrase("RAG (Retrieval-Augmented Generation)") == "rag retrieval augmented generation"


def test_consensus_requires_two_distinct_labeling_functions():
    row = {
        "record_id": "jd-1", "title": "Backend Engineer", "source": "test",
        "text": "We require Java and Spring Boot experience.",
        "source_skills": ["Java", "Spring Boot", "Python"],
    }
    esco = {"java": {"Java"}, "spring boot": {"Spring Boot"}}
    jobspiq = {"java": {"Java"}}
    result = label_record(row, esco, jobspiq, min_votes=2, min_score=0.60)
    assert "Java" in result["skills"]
    assert "Spring Boot" in result["skills"]
    assert "Python" not in result["skills"]
    assert result["label_quality"] == "WEAK_SUPERVISION_CONSENSUS_NOT_HUMAN_VERIFIED"


def test_candidate_without_two_sources_is_rejected():
    row = {
        "record_id": "jd-2", "title": "Analyst", "source": "test",
        "text": "Python is mentioned.",
        "source_skills": ["Python"],
    }
    result = label_record(row, {}, {}, min_votes=2, min_score=0.60)
    assert result["skills"] == []


def test_build_lookups_from_local_csv(tmp_path):
    esco_path = tmp_path / "esco.csv"
    with esco_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["canonical_label", "aliases"])
        w.writeheader()
        w.writerow({"canonical_label": "Java", "aliases": "Java language|JVM language"})
    job_path = tmp_path / "jobspiq.csv"
    with job_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["skill"])
        w.writeheader()
        w.writerow({"skill": "Java"})
    assert build_taxonomy_lookup({"Java"}, esco_path)["java"] == {"Java"}
    assert build_jobspiq_lookup({"Java"}, job_path)["java"] == {"Java"}


def test_generate_dataset_preserves_splits_and_writes_manifest(tmp_path):
    data_dir = tmp_path / "input"
    data_dir.mkdir()
    manifest = {"label_type": "weak/silver; NOT human-verified"}
    (data_dir / "dataset_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    for split, rid in [("train", "a"), ("validation", "b"), ("test", "c")]:
        row = {
            "record_id": rid, "title": "Java Engineer", "source": "source",
            "text": "Java is required for this role.",
            "skills": ["Java"], "label_quality": "WEAK_SILVER_LABEL",
        }
        (data_dir / f"{split}.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    esco = tmp_path / "esco.csv"
    with esco.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["canonical_label", "aliases"])
        w.writeheader()
        w.writerow({"canonical_label": "Java", "aliases": "Java language"})
    job = tmp_path / "job.csv"
    with job.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["skill"])
        w.writeheader()
        w.writerow({"skill": "Java"})
    out = tmp_path / "out"
    report = tmp_path / "report.json"
    label_report = tmp_path / "labels.csv"
    result = generate_dataset(
        data_dir=data_dir, esco_path=esco, jobspiq_path=job,
        output_dir=out, report_path=report, label_report_path=label_report,
    )
    assert result["record_count"] == 3
    assert result["status"] == "AUTOMATED_WEAK_SUPERVISION_DATASET_GENERATED"
    assert json.loads((out / "test.jsonl").read_text().splitlines()[0])["skills"] == ["Java"]
    assert json.loads(report.read_text())["label_type"] == "WEAK_SUPERVISION_CONSENSUS; NOT HUMAN_VERIFIED_GROUND_TRUTH"
    with pytest.raises(FileExistsError):
        generate_dataset(data_dir=data_dir, esco_path=esco, jobspiq_path=job, output_dir=out,
                         report_path=report, label_report_path=label_report)
