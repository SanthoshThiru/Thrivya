import hashlib
import json
from pathlib import Path

import pytest

from services import active_model


def make_reference(root: Path, monkeypatch):
    monkeypatch.setenv("THRIVYA_MODEL_ARTIFACT_ROOT", str(root))
    artifact = root / "role-ranker-v1.json"
    manifest = {
        "task": "role_recommendation_relevance",
        "model_name": "onet_weighted_role_ranker",
        "model_version": "test-v1",
        "ranking_method": "TEST_WEIGHTED_RANKER",
        "ranking_weights": {
            "profile_skill_overlap_percent": 0.5,
            "technology_coverage_percent": 0.35,
            "essential_coverage_percent": 0.15,
        },
    }
    artifact.write_text(json.dumps(manifest), encoding="utf-8")
    digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
    return {
        "registry_entry_id": 9,
        "task": manifest["task"],
        "model_name": manifest["model_name"],
        "model_version": manifest["model_version"],
        "artifact_relative_path": artifact.name,
        "artifact_sha256": digest,
    }


def test_loads_manifest_and_checksums(tmp_path, monkeypatch):
    reference = make_reference(tmp_path, monkeypatch)
    loaded = active_model.load_role_ranker_manifest(reference)
    assert loaded["registry_entry_id"] == 9
    assert loaded["model_version"] == "test-v1"
    assert loaded["ranking_weights"]["profile_skill_overlap_percent"] == 0.5


def test_rejects_changed_artifact(tmp_path, monkeypatch):
    reference = make_reference(tmp_path, monkeypatch)
    (tmp_path / reference["artifact_relative_path"]).write_text("{}", encoding="utf-8")
    with pytest.raises(active_model.ActiveModelArtifactError):
        active_model.load_role_ranker_manifest(reference)


def test_rejects_path_traversal(tmp_path, monkeypatch):
    reference = make_reference(tmp_path, monkeypatch)
    reference["artifact_relative_path"] = "../outside.json"
    with pytest.raises(active_model.ActiveModelArtifactError):
        active_model.load_role_ranker_manifest(reference)


