import csv
import json

import pytest

from scripts.phase6_17_prepare_blinded_annotation_queue import create_queue
from scripts.phase6_17_evaluate_human_annotations import evaluate


def write_jsonl(path, records):
    path.write_text("".join(json.dumps(x) + "\n" for x in records), encoding="utf-8")
    return path


def write_predictions(path, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=[
            "record_id", "phase6_13_predicted_skills"
        ])
        writer.writeheader()
        writer.writerows(rows)
    return path


def write_annotations(path, rows):
    fields = [
        "record_id", "human_reviewed_required_skills_json", "review_status",
        "reviewer_id_or_initials"
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    return path


def test_queue_is_blinded_and_has_empty_human_fields(tmp_path):
    source = write_jsonl(tmp_path / "test.jsonl", [
        {"record_id": "r1", "title": "Developer", "text": "Build APIs",
         "source": "sample", "weak_consensus_labels": ["Java"]}
    ])
    output = tmp_path / "queue.csv"
    assert create_queue(source, output) == 1
    with output.open(encoding="utf-8-sig", newline="") as handle:
        row = next(csv.DictReader(handle))
    assert row["review_status"] == "PENDING"
    assert row["human_reviewed_required_skills_json"] == ""
    assert "weak_consensus_labels" not in row
    assert "model_prediction" not in row


def test_queue_refuses_overwrite_by_default(tmp_path):
    source = write_jsonl(tmp_path / "test.jsonl", [
        {"record_id": "r1", "title": "Developer", "text": "Build APIs"}
    ])
    output = tmp_path / "queue.csv"
    create_queue(source, output)
    with pytest.raises(FileExistsError):
        create_queue(source, output)


def test_queue_rejects_duplicate_source_ids(tmp_path):
    source = write_jsonl(tmp_path / "test.jsonl", [
        {"record_id": "r1", "title": "Developer", "text": "Build APIs"},
        {"record_id": "r1", "title": "Developer 2", "text": "Build systems"},
    ])
    with pytest.raises(ValueError, match="Duplicate"):
        create_queue(source, tmp_path / "queue.csv")


def test_evaluation_waits_until_30_approved_rows(tmp_path):
    predictions = write_predictions(tmp_path / "pred.csv", [
        {"record_id": "r1", "phase6_13_predicted_skills": '["Java"]'}
    ])
    annotations = write_annotations(tmp_path / "ann.csv", [{
        "record_id": "r1", "human_reviewed_required_skills_json": '["Java"]',
        "review_status": "APPROVED", "reviewer_id_or_initials": "AB"
    }])
    result = evaluate(annotations, predictions)
    assert result["status"] == "HUMAN_ANNOTATIONS_INSUFFICIENT_FOR_PRELIMINARY_METRICS"
    assert result["metrics_against_human_reviewed_labels"] is None


def test_evaluation_computes_metrics_after_30_approved_rows(tmp_path):
    pred_rows, ann_rows = [], []
    for i in range(30):
        rid = f"r{i}"
        pred_rows.append({"record_id": rid, "phase6_13_predicted_skills": '["Java"]'})
        ann_rows.append({
            "record_id": rid, "human_reviewed_required_skills_json": '["Java"]',
            "review_status": "APPROVED", "reviewer_id_or_initials": "AB"
        })
    predictions = write_predictions(tmp_path / "pred.csv", pred_rows)
    annotations = write_annotations(tmp_path / "ann.csv", ann_rows)
    result = evaluate(annotations, predictions)
    assert result["metrics_against_human_reviewed_labels"]["micro_f1"] == 1.0
    assert result["status"] == "PRELIMINARY_HUMAN_EVALUATION_AVAILABLE_RELEASE_GATE_BLOCKED"
    assert result["governance"]["model_activated"] is False


def test_approved_row_requires_reviewer_and_valid_json(tmp_path):
    predictions = write_predictions(tmp_path / "pred.csv", [
        {"record_id": "r1", "phase6_13_predicted_skills": '["Java"]'}
    ])
    annotations = write_annotations(tmp_path / "ann.csv", [{
        "record_id": "r1", "human_reviewed_required_skills_json": '["Java"]',
        "review_status": "APPROVED", "reviewer_id_or_initials": ""
    }])
    result = evaluate(annotations, predictions)
    assert result["counts"]["invalid"] == 1
    assert result["validation_errors"]


def test_rejected_and_pending_rows_are_not_scored(tmp_path):
    predictions = write_predictions(tmp_path / "pred.csv", [
        {"record_id": "r1", "phase6_13_predicted_skills": '["Java"]'},
        {"record_id": "r2", "phase6_13_predicted_skills": '["Python"]'},
    ])
    annotations = write_annotations(tmp_path / "ann.csv", [
        {"record_id": "r1", "human_reviewed_required_skills_json": "",
         "review_status": "REJECTED", "reviewer_id_or_initials": "AB"},
        {"record_id": "r2", "human_reviewed_required_skills_json": "",
         "review_status": "PENDING", "reviewer_id_or_initials": ""},
    ])
    result = evaluate(annotations, predictions)
    assert result["counts"]["rejected"] == 1
    assert result["counts"]["pending"] == 1
    assert result["counts"]["approved_human_annotations"] == 0


def test_annotation_skill_array_rejects_duplicates(tmp_path):
    predictions = write_predictions(tmp_path / "pred.csv", [
        {"record_id": "r1", "phase6_13_predicted_skills": '["Java"]'}
    ])
    annotations = write_annotations(tmp_path / "ann.csv", [{
        "record_id": "r1", "human_reviewed_required_skills_json": '["Java"," java "]',
        "review_status": "APPROVED", "reviewer_id_or_initials": "AB"
    }])
    result = evaluate(annotations, predictions)
    assert result["counts"]["invalid"] == 1
    assert "duplicate skill" in result["validation_errors"][0]


def test_duplicate_annotation_ids_are_reported(tmp_path):
    predictions = write_predictions(tmp_path / "pred.csv", [
        {"record_id": "r1", "phase6_13_predicted_skills": '["Java"]'}
    ])
    annotations = write_annotations(tmp_path / "ann.csv", [
        {"record_id": "r1", "human_reviewed_required_skills_json": '["Java"]',
         "review_status": "APPROVED", "reviewer_id_or_initials": "AB"},
        {"record_id": "r1", "human_reviewed_required_skills_json": '["Java"]',
         "review_status": "APPROVED", "reviewer_id_or_initials": "AB"},
    ])
    result = evaluate(annotations, predictions)
    assert result["counts"]["invalid"] == 1


def test_model_governance_stays_disabled_even_at_100_rows(tmp_path):
    pred_rows, ann_rows = [], []
    for i in range(100):
        rid = f"r{i}"
        pred_rows.append({"record_id": rid, "phase6_13_predicted_skills": '["Java"]'})
        ann_rows.append({
            "record_id": rid, "human_reviewed_required_skills_json": '["Java"]',
            "review_status": "APPROVED", "reviewer_id_or_initials": "AB"
        })
    predictions = write_predictions(tmp_path / "pred.csv", pred_rows)
    annotations = write_annotations(tmp_path / "ann.csv", ann_rows)
    result = evaluate(annotations, predictions)
    assert result["status"] == "HUMAN_EVALUATION_THRESHOLD_MET_REQUIRES_GOVERNANCE_REVIEW"
    assert result["release_gates"]["at_least_100_approved_rows"] is True
    assert result["governance"]["model_approved"] is False
    assert result["governance"]["model_deployed"] is False



def test_evaluation_matches_skill_labels_case_insensitively(tmp_path):
    predictions = write_predictions(tmp_path / "pred.csv", [
        {"record_id": f"r{i}", "phase6_13_predicted_skills": '["Java"]'}
        for i in range(30)
    ])
    annotations = write_annotations(tmp_path / "ann.csv", [
        {"record_id": f"r{i}", "human_reviewed_required_skills_json": '["JAVA"]',
         "review_status": "APPROVED", "reviewer_id_or_initials": "AB"}
        for i in range(30)
    ])
    result = evaluate(annotations, predictions)
    assert result["metrics_against_human_reviewed_labels"]["micro_f1"] == 1.0
