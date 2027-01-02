import csv
import json
from pathlib import Path

import pytest

from scripts.phase6_12_validate_human_annotations import (
    evaluate_annotations,
    parse_json_string_array,
)


def _fixture(tmp_path: Path, statuses=None):
    ids = ["jd-001", "jd-002", "jd-003"]
    statuses = statuses or ["APPROVED", "APPROVED", "APPROVED"]
    queue = tmp_path / "queue.csv"
    fields = [
        "record_id", "source", "title", "job_description",
        "human_reviewed_required_skills_json", "review_status",
        "reviewer_id_or_initials", "review_notes", "batch_number",
    ]
    rows = [
        {"record_id": ids[0], "source": "s", "title": "Backend", "job_description": "Java and SQL",
         "human_reviewed_required_skills_json": '["Java", "SQL"]', "review_status": statuses[0],
         "reviewer_id_or_initials": "AB", "review_notes": "Reviewed", "batch_number": "1"},
        {"record_id": ids[1], "source": "s", "title": "Analyst", "job_description": "Python",
         "human_reviewed_required_skills_json": '["Python"]', "review_status": statuses[1],
         "reviewer_id_or_initials": "AB", "review_notes": "Reviewed", "batch_number": "1"},
        {"record_id": ids[2], "source": "s", "title": "Engineer", "job_description": "Java",
         "human_reviewed_required_skills_json": '[]', "review_status": statuses[2],
         "reviewer_id_or_initials": "AB", "review_notes": "No listed skills", "batch_number": "1"},
    ]
    with queue.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields); writer.writeheader(); writer.writerows(rows)
    comparison = tmp_path / "comparison.json"
    comparison.write_text(json.dumps({
        "phase": "6.10", "status": "COMPARISON_COMPLETED_ON_SHARED_SILVER_TEST_SET",
        "shared_skill_vocabulary": ["Java", "SQL", "Python"],
    }), encoding="utf-8")
    predictions = tmp_path / "predictions.csv"
    pred_rows = [
        {"record_id": ids[0], "esco_exact_phrase_predictions": '["Java"]', "supervised_predictions": '["Java", "SQL"]'},
        {"record_id": ids[1], "esco_exact_phrase_predictions": '["Python"]', "supervised_predictions": '["Python"]'},
        {"record_id": ids[2], "esco_exact_phrase_predictions": '[]', "supervised_predictions": '["Java"]'},
    ]
    with predictions.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(pred_rows[0])); writer.writeheader(); writer.writerows(pred_rows)
    return queue, comparison, predictions


def test_parse_json_string_array_accepts_empty_and_labels():
    assert parse_json_string_array('[]', 'x') == ([], None)
    assert parse_json_string_array('[" Java ", "SQL"]', 'x') == (["Java", "SQL"], None)


@pytest.mark.parametrize("raw", ['not-json', '"Java"', '[1]', '[" "]', '["Java", "java"]'])
def test_parse_json_string_array_rejects_invalid_or_duplicate_labels(raw):
    labels, error = parse_json_string_array(raw, "jd-1")
    assert labels is None
    assert error


def test_incomplete_annotations_do_not_produce_metrics(tmp_path):
    queue, comparison, predictions = _fixture(tmp_path, ["APPROVED", "TODO", "APPROVED"])
    report = evaluate_annotations(queue, comparison, predictions,
        tmp_path / "out.json", tmp_path / "per-label.csv", tmp_path / "per-record.csv")
    assert report["status"] == "WAITING_FOR_COMPLETE_HUMAN_ANNOTATIONS"
    assert report["approved_annotation_count"] == 2
    assert report["metrics"] is None
    assert not (tmp_path / "per-label.csv").exists()


def test_complete_annotations_produce_human_ground_truth_metrics(tmp_path):
    queue, comparison, predictions = _fixture(tmp_path)
    report = evaluate_annotations(queue, comparison, predictions,
        tmp_path / "out.json", tmp_path / "per-label.csv", tmp_path / "per-record.csv")
    assert report["status"] == "HUMAN_GROUND_TRUTH_EVALUATION_COMPLETED"
    assert report["metrics_record_count"] == 3
    assert report["metrics"]["phase6_9_supervised_model"]["micro_f1"] == pytest.approx(6 / 7)
    assert (tmp_path / "per-label.csv").is_file()
    assert (tmp_path / "per-record.csv").is_file()


def test_approved_row_requires_reviewer_initials(tmp_path):
    queue, comparison, predictions = _fixture(tmp_path)
    rows = list(csv.DictReader(queue.open(encoding="utf-8-sig")))
    rows[0]["reviewer_id_or_initials"] = ""
    with queue.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    report = evaluate_annotations(queue, comparison, predictions,
        tmp_path / "out.json", tmp_path / "per-label.csv", tmp_path / "per-record.csv")
    assert report["status"] == "ANNOTATION_VALIDATION_FAILED"
    assert any("requires reviewer initials" in e for e in report["validation_errors"])
    assert report["metrics"] is None


def test_approved_row_requires_valid_json_even_when_empty_is_allowed(tmp_path):
    queue, comparison, predictions = _fixture(tmp_path)
    rows = list(csv.DictReader(queue.open(encoding="utf-8-sig")))
    rows[0]["human_reviewed_required_skills_json"] = ""
    with queue.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    report = evaluate_annotations(queue, comparison, predictions,
        tmp_path / "out.json", tmp_path / "per-label.csv", tmp_path / "per-record.csv")
    assert report["status"] == "ANNOTATION_VALIDATION_FAILED"
    assert any("requires a JSON skills array" in e for e in report["validation_errors"])


def test_out_of_vocabulary_skills_are_reported_and_excluded_from_closed_set_metrics(tmp_path):
    queue, comparison, predictions = _fixture(tmp_path)
    rows = list(csv.DictReader(queue.open(encoding="utf-8-sig")))
    rows[0]["human_reviewed_required_skills_json"] = '["Java", "Kubernetes"]'
    with queue.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    report = evaluate_annotations(queue, comparison, predictions,
        tmp_path / "out.json", tmp_path / "per-label.csv", tmp_path / "per-record.csv")
    assert report["out_of_vocabulary_human_skill_mentions"] == 1
    assert report["out_of_vocabulary_skill_frequency"] == {"Kubernetes": 1}
    assert report["metrics"] is not None


def test_queue_prediction_id_mismatch_blocks_metrics(tmp_path):
    queue, comparison, predictions = _fixture(tmp_path)
    rows = list(csv.DictReader(predictions.open(encoding="utf-8-sig")))
    rows[-1]["record_id"] = "unexpected"
    with predictions.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    report = evaluate_annotations(queue, comparison, predictions,
        tmp_path / "out.json", tmp_path / "per-label.csv", tmp_path / "per-record.csv")
    assert report["status"] == "ANNOTATION_VALIDATION_FAILED"
    assert report["metrics"] is None


def test_unsupported_status_blocks_metrics(tmp_path):
    queue, comparison, predictions = _fixture(tmp_path)
    rows = list(csv.DictReader(queue.open(encoding="utf-8-sig")))
    rows[0]["review_status"] = "DONE"
    with queue.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    report = evaluate_annotations(queue, comparison, predictions,
        tmp_path / "out.json", tmp_path / "per-label.csv", tmp_path / "per-record.csv")
    assert report["status"] == "ANNOTATION_VALIDATION_FAILED"


def test_existing_outputs_require_explicit_overwrite(tmp_path):
    queue, comparison, predictions = _fixture(tmp_path)
    output = tmp_path / "out.json"
    output.write_text("old", encoding="utf-8")
    with pytest.raises(FileExistsError, match="already exists"):
        evaluate_annotations(queue, comparison, predictions,
            output, tmp_path / "per-label.csv", tmp_path / "per-record.csv")
