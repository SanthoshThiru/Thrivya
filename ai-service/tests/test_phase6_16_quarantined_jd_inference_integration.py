import hashlib
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.jd_model_preview_routes import router
from services import experimental_jd_skill_model as model_service


app = FastAPI()
app.include_router(router)


def test_preview_endpoint_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv(model_service.ENABLE_ENV, raising=False)
    response = TestClient(app).post(
        "/v1/jobs/skills/experimental-preview",
        json={"title": "Java Backend Developer", "description": "Java Spring Boot SQL REST APIs"},
    )
    assert response.status_code == 503
    assert "disabled" in response.json()["detail"].lower()


def test_preview_endpoint_returns_experimental_provenance_when_explicitly_enabled(monkeypatch):
    monkeypatch.setenv(model_service.ENABLE_ENV, "true")
    model_service.clear_model_cache()
    response = TestClient(app).post(
        "/v1/jobs/skills/experimental-preview",
        json={
            "title": "Java Backend Developer",
            "description": "Build REST APIs using Java, Spring Boot, PostgreSQL and Docker.",
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "EXPERIMENTAL_PREVIEW_ONLY"
    assert payload["task"] == "jd_skill_extraction"
    assert payload["production_eligible"] is False
    assert payload["label_quality"] == "WEAK_SUPERVISION_NOT_HUMAN_VERIFIED"
    assert len(payload["artifact_sha256"]) == 64
    assert isinstance(payload["predicted_skills"], list)
    model_service.clear_model_cache()


def test_preview_rejects_blank_or_extra_fields():
    client = TestClient(app)
    blank = client.post(
        "/v1/jobs/skills/experimental-preview",
        json={"title": " ", "description": "valid description"},
    )
    extra = client.post(
        "/v1/jobs/skills/experimental-preview",
        json={"title": "Developer", "description": "Java", "user_id": 42},
    )
    assert blank.status_code == 422
    assert extra.status_code == 422


def test_preview_service_refuses_artifact_checksum_mismatch(tmp_path, monkeypatch):
    artifact_path = tmp_path / "model.joblib"
    artifact_path.write_bytes(b"tampered")
    manifest_path = tmp_path / "manifest.json"
    manifest = {
        "phase": "6.15",
        "candidate": {
            "task": "jd_skill_extraction",
            "model_name": model_service.EXPECTED_MODEL,
            "source_artifact_relative_path": "model.joblib",
            "source_artifact_sha256": hashlib.sha256(b"expected").hexdigest(),
        },
        "governance": {
            "candidate_manifest_only": True,
            "activation_allowed": False,
            "deployment_allowed": False,
        },
    }
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(model_service, "AI_DIR", tmp_path)
    monkeypatch.setattr(model_service, "MANIFEST_PATH", manifest_path)
    model_service.clear_model_cache()
    with pytest.raises(model_service.ExperimentalModelUnavailable, match="checksum"):
        model_service._load_verified_artifact(str(manifest_path))
    model_service.clear_model_cache()


def test_preview_service_rejects_path_traversal(tmp_path, monkeypatch):
    manifest_path = tmp_path / "manifest.json"
    manifest = {
        "phase": "6.15",
        "candidate": {
            "task": "jd_skill_extraction",
            "model_name": model_service.EXPECTED_MODEL,
            "source_artifact_relative_path": "../outside.joblib",
            "source_artifact_sha256": "0" * 64,
        },
        "governance": {
            "candidate_manifest_only": True,
            "activation_allowed": False,
            "deployment_allowed": False,
        },
    }
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(model_service, "AI_DIR", tmp_path)
    model_service.clear_model_cache()
    with pytest.raises(model_service.ExperimentalModelUnavailable, match="escapes"):
        model_service._load_verified_artifact(str(manifest_path))
    model_service.clear_model_cache()


def test_preview_does_not_allow_manifest_to_claim_activation(tmp_path, monkeypatch):
    manifest_path = tmp_path / "manifest.json"
    manifest = {
        "phase": "6.15",
        "candidate": {"task": "jd_skill_extraction", "model_name": model_service.EXPECTED_MODEL},
        "governance": {
            "candidate_manifest_only": True,
            "activation_allowed": True,
            "deployment_allowed": False,
        },
    }
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(model_service, "AI_DIR", tmp_path)
    model_service.clear_model_cache()
    with pytest.raises(model_service.ExperimentalModelUnavailable, match="permits activation"):
        model_service._load_verified_artifact(str(manifest_path))
    model_service.clear_model_cache()


def test_preview_response_never_claims_production_eligibility(monkeypatch):
    monkeypatch.setenv(model_service.ENABLE_ENV, "true")
    model_service.clear_model_cache()
    result = model_service.predict_experimental_jd_skills(
        "Data Engineer", "Python, SQL, PostgreSQL, data pipelines and ETL."
    )
    assert result["production_eligible"] is False
    assert "human ground truth" in " ".join(result["limitations"]).lower()
    model_service.clear_model_cache()
