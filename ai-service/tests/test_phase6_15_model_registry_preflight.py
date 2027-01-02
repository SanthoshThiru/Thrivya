import hashlib
import json

import pytest

from scripts.phase6_15_model_registry_preflight import (
    build_registry_preflight,
    run,
    sha256_file,
)


def write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def fixture_inputs(tmp_path, coverage=0.826, human_gate="BLOCKED"):
    artifact = tmp_path / "model.joblib"
    artifact.write_bytes(b"experimental-weak-label-model")
    phase613 = {
        "phase": "6.13",
        "status": "EXPERIMENTAL_MODEL_TRAINED_AND_COMPARED_ON_WEAK_SUPERVISION_LABELS",
        "model_name": "tfidf_ovr_sgd_jd_skill_consensus_model",
        "algorithm": "TF-IDF + One-vs-Rest SGDClassifier",
        "label_type": "WEAK_SUPERVISION_CONSENSUS; NOT HUMAN_VERIFIED_GROUND_TRUTH",
        "dataset": {
            "split_counts": {"test": 457},
            "retained_model_label_count": 24,
            "test_label_coverage_in_model_vocabulary": coverage,
        },
        "phase6_13_test_metrics_against_weak_consensus_labels": {"micro_f1": 0.8266},
    }
    p613 = write_json(tmp_path / "phase613.json", phase613)
    phase614 = {
        "phase": "6.14",
        "status": "DIAGNOSTICS_COMPLETED_RELEASE_BLOCKED",
        "inputs": {
            "artifact_sha256": sha256_file(artifact),
            "phase6_13_report_sha256": sha256_file(p613),
        },
        "release_gates": [
            {"gate": "phase6_13_artifact_and_prediction_integrity", "status": "PASS"},
            {"gate": "weak_label_provenance_disclosed", "status": "PASS"},
            {"gate": "formatting_robustness", "status": "PASS"},
            {"gate": "test_label_vocabulary_coverage_at_least_95_percent",
             "status": "PASS" if coverage >= 0.95 else "BLOCKED"},
            {"gate": "independent_human_ground_truth_available", "status": human_gate},
            {"gate": "production_activation", "status": "BLOCKED"},
        ],
    }
    p614 = write_json(tmp_path / "phase614.json", phase614)
    return artifact, p613, p614


def test_sha256_file_is_stable(tmp_path):
    file = tmp_path / "x.bin"
    file.write_bytes(b"abc")
    assert sha256_file(file) == hashlib.sha256(b"abc").hexdigest()


def test_preflight_quarantines_candidate_when_release_gates_are_blocked(tmp_path):
    artifact, p613, p614 = fixture_inputs(tmp_path)
    preflight, manifest = build_registry_preflight(artifact, p613, p614)

    assert preflight["status"] == "REGISTRY_PREFLIGHT_COMPLETED_CANDIDATE_QUARANTINED"
    assert preflight["artifact_sha256_verified"] is True
    assert preflight["registry_registration_allowed"] is False
    assert preflight["activation_allowed"] is False
    assert "independent_human_ground_truth_available" in preflight["blocking_gates"]
    assert manifest["governance"]["candidate_manifest_only"] is True
    assert manifest["java_registry_compatibility"]["registration_payload_generated"] is False


def test_preflight_blocks_coverage_below_95_percent(tmp_path):
    artifact, p613, p614 = fixture_inputs(tmp_path, coverage=0.949)
    preflight, _ = build_registry_preflight(artifact, p613, p614)
    assert "test_label_vocabulary_coverage_at_least_95_percent" in preflight["blocking_gates"]


def test_preflight_allows_only_manifest_when_all_reported_gates_pass(tmp_path):
    artifact, p613, p614 = fixture_inputs(tmp_path, coverage=0.96, human_gate="PASS")
    preflight, manifest = build_registry_preflight(artifact, p613, p614)

    # Phase 6.15 still never registers or activates; it only prepares a manifest.
    assert preflight["blocking_gates"] == ["production_activation"]
    assert preflight["registry_registration_allowed"] is False
    assert manifest["governance"]["activation_allowed"] is False


def test_artifact_checksum_mismatch_is_rejected(tmp_path):
    artifact, p613, p614 = fixture_inputs(tmp_path)
    artifact.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="artifact checksum"):
        build_registry_preflight(artifact, p613, p614)


def test_phase613_report_checksum_mismatch_is_rejected(tmp_path):
    artifact, p613, p614 = fixture_inputs(tmp_path)
    p613.write_text(p613.read_text(encoding="utf-8") + " ", encoding="utf-8")
    with pytest.raises(ValueError, match="Phase 6.13 report checksum"):
        build_registry_preflight(artifact, p613, p614)


def test_run_writes_manifest_and_preflight_without_mutating_artifact(tmp_path):
    artifact, p613, p614 = fixture_inputs(tmp_path)
    before = sha256_file(artifact)
    report_path = tmp_path / "out" / "preflight.json"
    manifest_path = tmp_path / "out" / "manifest.json"

    preflight, manifest = run(
        artifact, p613, p614, report_path, manifest_path
    )

    assert report_path.is_file()
    assert manifest_path.is_file()
    assert json.loads(report_path.read_text())["status"] == preflight["status"]
    assert json.loads(manifest_path.read_text())["candidate"] == manifest["candidate"]
    assert sha256_file(artifact) == before
