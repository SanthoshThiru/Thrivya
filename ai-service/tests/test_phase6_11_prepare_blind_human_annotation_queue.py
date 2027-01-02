import csv
import json
from pathlib import Path

import pytest

from scripts.phase6_11_prepare_blind_human_annotation_queue import (
    build_queue,
    load_test_records,
    prepare_queue,
    validate_comparison,
)


def _write_inputs(tmp_path: Path):
    data = tmp_path / "test.jsonl"
    rows = [
        {
            "record_id": "jd-001",
            "source": "source-a",
            "title": "Backend Developer",
            "text": "Must have Java and SQL experience.",
            "skills": ["Java", "SQL"],
            "label_quality": "WEAK_SILVER_LABEL",
        },
        {
            "record_id": "jd-002",
            "source": "source-b",
            "title": "Data Analyst",
            "text": "Experience with Python and dashboards.",
            "skills": ["Python"],
            "label_quality": "WEAK_SILVER_LABEL",
        },
    ]
    data.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    comparison = tmp_path / "comparison.json"
    comparison.write_text(json.dumps({
        "phase": "6.10",
        "status": "COMPARISON_COMPLETED_ON_SHARED_SILVER_TEST_SET",
        "evaluation_basis": "weak/silver labels; NOT human-verified ground truth",
        "test_record_count": 2,
    }), encoding="utf-8")
    return data, comparison


def test_load_test_records_keeps_content_but_not_silver_labels(tmp_path):
    data, _ = _write_inputs(tmp_path)
    rows = load_test_records(data)
    assert len(rows) == 2
    assert rows[0]["record_id"] == "jd-001"
    assert rows[0]["job_description"] == "Must have Java and SQL experience."
    assert "skills" not in rows[0]


def test_build_queue_is_blind_and_batched():
    rows = [
        {"record_id": f"jd-{i}", "source": "src", "title": "Role", "job_description": "Full JD"}
        for i in range(1, 6)
    ]
    queue = build_queue(rows, batch_size=2)
    assert [row["batch_number"] for row in queue] == ["1", "1", "2", "2", "3"]
    assert all(row["review_status"] == "TODO" for row in queue)
    assert all(row["human_reviewed_required_skills_json"] == "" for row in queue)
    assert all("silver" not in " ".join(row.keys()).casefold() for row in queue)
    assert all("predictions" not in " ".join(row.keys()).casefold() for row in queue)


def test_validate_comparison_requires_phase610_and_matching_count(tmp_path):
    _, comparison = _write_inputs(tmp_path)
    assert validate_comparison(comparison, 2)["phase"] == "6.10"
    with pytest.raises(ValueError, match="test count"):
        validate_comparison(comparison, 3)


def test_prepare_queue_writes_all_records_and_manifest(tmp_path):
    data, comparison = _write_inputs(tmp_path)
    queue_path = tmp_path / "out" / "queue.csv"
    report_path = tmp_path / "out" / "manifest.json"
    manifest = prepare_queue(
        data_path=data,
        comparison_path=comparison,
        queue_path=queue_path,
        report_path=report_path,
        batch_size=1,
    )
    assert manifest["record_count"] == 2
    assert manifest["batch_count"] == 2
    assert manifest["annotation_policy"]["silver_labels_exported"] is False
    assert manifest["annotation_policy"]["model_predictions_exported"] is False
    with queue_path.open(encoding="utf-8-sig", newline="") as handle:
        records = list(csv.DictReader(handle))
    assert len(records) == 2
    assert records[0]["review_status"] == "TODO"
    assert records[0]["human_reviewed_required_skills_json"] == ""
    assert json.loads(report_path.read_text(encoding="utf-8"))["phase"] == "6.11"


def test_prepare_queue_refuses_to_overwrite_existing_outputs(tmp_path):
    data, comparison = _write_inputs(tmp_path)
    queue_path = tmp_path / "queue.csv"
    report_path = tmp_path / "manifest.json"
    queue_path.write_text("existing", encoding="utf-8")
    with pytest.raises(FileExistsError, match="already exists"):
        prepare_queue(
            data_path=data,
            comparison_path=comparison,
            queue_path=queue_path,
            report_path=report_path,
        )


def test_load_test_records_rejects_duplicate_ids(tmp_path):
    data, _ = _write_inputs(tmp_path)
    lines = data.read_text(encoding="utf-8").splitlines()
    data.write_text("\n".join([lines[0], lines[0]]) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate record_id"):
        load_test_records(data)
