from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import pytest

AI_ROOT = Path(__file__).resolve().parents[1]
if str(AI_ROOT) not in sys.path:
    sys.path.insert(0, str(AI_ROOT))

from scripts.phase6_5_export_jd_skill_predictions import (
    MODEL_NAME,
    MODEL_VERSION,
    export_predictions,
    read_rows,
)


def write_input(path: Path, rows: list[dict[str, str]]) -> None:
    columns = ["record_id", "title", "job_description"]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def test_read_rows_valid_input(tmp_path):
    path = tmp_path / "input.csv"
    write_input(path, [{"record_id": "a1", "title": "Developer", "job_description": "Build APIs"}])
    assert read_rows(path)[0]["record_id"] == "a1"


def test_read_rows_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        read_rows(tmp_path / "missing.csv")


def test_read_rows_missing_required_column(tmp_path):
    path = tmp_path / "bad.csv"
    path.write_text("record_id,title\n1,Engineer\n", encoding="utf-8")
    with pytest.raises(ValueError, match="job_description"):
        read_rows(path)


def test_read_rows_blank_record_id(tmp_path):
    path = tmp_path / "bad.csv"
    write_input(path, [{"record_id": "", "title": "Engineer", "job_description": "Build"}])
    with pytest.raises(ValueError, match="record_id is blank"):
        read_rows(path)


def test_read_rows_duplicate_id(tmp_path):
    path = tmp_path / "bad.csv"
    rows = [{"record_id": "x", "title": "A", "job_description": "one"},
            {"record_id": "x", "title": "B", "job_description": "two"}]
    write_input(path, rows)
    with pytest.raises(ValueError, match="duplicate record_id"):
        read_rows(path)


def test_read_rows_blank_title(tmp_path):
    path = tmp_path / "bad.csv"
    write_input(path, [{"record_id": "x", "title": " ", "job_description": "Build"}])
    with pytest.raises(ValueError, match="title is blank"):
        read_rows(path)


def test_read_rows_blank_description(tmp_path):
    path = tmp_path / "bad.csv"
    write_input(path, [{"record_id": "x", "title": "Engineer", "job_description": " "}])
    with pytest.raises(ValueError, match="job_description is blank"):
        read_rows(path)


def test_export_writes_phase64_compatible_predictions(tmp_path, monkeypatch):
    from services import jd_skill_extractor

    def fake_extract(title, description):
        assert title == "Backend Engineer"
        assert description == "Build Java APIs"
        return {
            "matching_method": "EXACT_CANONICAL_LABEL_OR_ALIAS",
            "candidates": [
                {"skill": "Java", "ambiguous_phrase": False},
                {"skill": "Spring Boot", "ambiguous_phrase": True},
                {"skill": "Java", "ambiguous_phrase": False},
            ],
        }

    monkeypatch.setattr(jd_skill_extractor, "extract_jd_skill_candidates", fake_extract)
    source = tmp_path / "input.csv"
    output = tmp_path / "predictions.csv"
    write_input(source, [{
        "record_id": "jd-1", "title": "Backend Engineer",
        "job_description": "Build Java APIs",
    }])

    report = export_predictions(source, output)
    with output.open("r", encoding="utf-8-sig", newline="") as handle:
        row = next(csv.DictReader(handle))

    assert row["record_id"] == "jd-1"
    assert json.loads(row["predicted_required_skills_json"]) == ["Java", "Spring Boot"]
    assert row["model_name"] == MODEL_NAME
    assert row["model_version"] == MODEL_VERSION
    assert report["prediction_rows"] == 1
    assert report["candidate_count"]["total"] == 2
    assert report["ambiguous_candidate_count_total"] == 1
    assert report["model_trained"] is False


def test_export_empty_input_creates_header_and_empty_report(tmp_path, monkeypatch):
    from services import jd_skill_extractor
    monkeypatch.setattr(jd_skill_extractor, "extract_jd_skill_candidates",
                        lambda title, description: {"candidates": []})
    source = tmp_path / "input.csv"
    output = tmp_path / "predictions.csv"
    write_input(source, [])
    report = export_predictions(source, output)
    assert report["status"] == "NO_INPUT_ROWS"
    assert report["prediction_rows"] == 0
    with output.open("r", encoding="utf-8-sig", newline="") as handle:
        assert next(csv.reader(handle))[0] == "record_id"
