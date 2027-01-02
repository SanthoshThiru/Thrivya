"""Quarantined, developer-only inference for the Phase 6.13 JD skill model.

This adapter is deliberately separate from the existing ESCO phrase matcher.
It validates the Phase 6.15 manifest and artifact checksum on every cold load.
It never changes registry state, database rows, taxonomy data, or model files.
"""
from __future__ import annotations

import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import joblib

AI_DIR = Path(__file__).resolve().parents[1]
MANIFEST_PATH = AI_DIR / "reports" / "phase6_15_candidate_registry_manifest.json"
DEFAULT_ARTIFACT_PATH = AI_DIR / "artifacts" / "phase6_13_jd_skill_consensus_model.joblib"
ENABLE_ENV = "THRIVYA_ENABLE_EXPERIMENTAL_JD_SKILL_PREVIEW"
EXPECTED_TASK = "jd_skill_extraction"
EXPECTED_MODEL = "tfidf_ovr_sgd_jd_skill_consensus_model"


class ExperimentalModelUnavailable(RuntimeError):
    """Raised when the quarantined model cannot safely serve a dev preview."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _preview_enabled() -> bool:
    return os.getenv(ENABLE_ENV, "false").strip().casefold() in {"1", "true", "yes", "on"}


@lru_cache(maxsize=1)
def _load_verified_artifact(manifest_path_text: str) -> tuple[dict[str, Any], dict[str, Any], str]:
    manifest_path = Path(manifest_path_text).resolve()
    try:
        manifest_path.relative_to(AI_DIR.resolve())
    except ValueError as exc:
        raise ExperimentalModelUnavailable("Candidate manifest path is outside the AI service directory.") from exc
    if not manifest_path.is_file():
        raise ExperimentalModelUnavailable("Phase 6.15 candidate manifest is unavailable.")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ExperimentalModelUnavailable("Phase 6.15 candidate manifest is invalid.") from exc

    candidate = manifest.get("candidate", {})
    governance = manifest.get("governance", {})
    if manifest.get("phase") != "6.15" or candidate.get("task") != EXPECTED_TASK:
        raise ExperimentalModelUnavailable("Candidate manifest does not identify the expected JD skill task.")
    if candidate.get("model_name") != EXPECTED_MODEL:
        raise ExperimentalModelUnavailable("Candidate model identity does not match the expected model.")
    if governance.get("candidate_manifest_only") is not True:
        raise ExperimentalModelUnavailable("Candidate governance state is not quarantined manifest-only.")
    if governance.get("activation_allowed") is not False or governance.get("deployment_allowed") is not False:
        raise ExperimentalModelUnavailable("Candidate manifest unexpectedly permits activation or deployment.")

    relative = candidate.get("source_artifact_relative_path")
    expected_hash = str(candidate.get("source_artifact_sha256", "")).lower()
    if not isinstance(relative, str) or not relative:
        raise ExperimentalModelUnavailable("Candidate artifact path is missing.")
    artifact_path = (AI_DIR / relative).resolve()
    try:
        artifact_path.relative_to(AI_DIR.resolve())
    except ValueError as exc:
        raise ExperimentalModelUnavailable("Candidate artifact path escapes the AI service directory.") from exc
    if not artifact_path.is_file():
        raise ExperimentalModelUnavailable("Candidate model artifact is unavailable.")
    if len(expected_hash) != 64 or _sha256(artifact_path) != expected_hash:
        raise ExperimentalModelUnavailable("Candidate model artifact checksum verification failed.")

    try:
        artifact = joblib.load(artifact_path)
    except Exception as exc:  # joblib/sklearn may raise several deserialization errors
        raise ExperimentalModelUnavailable("Candidate model artifact could not be loaded.") from exc
    if not isinstance(artifact, dict):
        raise ExperimentalModelUnavailable("Candidate model artifact has an unexpected structure.")
    required = {"vectorizer", "classifier", "classes", "threshold", "model_name", "label_type"}
    if not required.issubset(artifact):
        raise ExperimentalModelUnavailable("Candidate model artifact is missing required components.")
    if artifact.get("model_name") != EXPECTED_MODEL:
        raise ExperimentalModelUnavailable("Loaded model identity does not match the candidate manifest.")
    classes = artifact.get("classes")
    threshold = artifact.get("threshold")
    if not isinstance(classes, list) or not classes or not all(isinstance(x, str) for x in classes):
        raise ExperimentalModelUnavailable("Candidate model labels are invalid.")
    if not isinstance(threshold, (float, int)) or not 0.0 <= float(threshold) <= 1.0:
        raise ExperimentalModelUnavailable("Candidate model threshold is invalid.")
    if "WEAK_SUPERVISION" not in str(artifact.get("label_type", "")).upper():
        raise ExperimentalModelUnavailable("Candidate model label provenance is not disclosed as weak supervision.")
    return manifest, artifact, _sha256(artifact_path)


def clear_model_cache() -> None:
    """Clear cached artifact after tests or an intentional local artifact replacement."""
    _load_verified_artifact.cache_clear()


def predict_experimental_jd_skills(title: str, description: str) -> dict[str, Any]:
    if not _preview_enabled():
        raise ExperimentalModelUnavailable(
            "Experimental JD skill preview is disabled. Enable it explicitly for local developer testing only."
        )
    manifest, artifact, artifact_hash = _load_verified_artifact(str(MANIFEST_PATH))
    text = f"{title.strip()}\n{description.strip()}"
    try:
        features = artifact["vectorizer"].transform([text])
        probabilities = artifact["classifier"].predict_proba(features)[0]
    except Exception as exc:
        raise ExperimentalModelUnavailable("Experimental model inference failed.") from exc
    classes = artifact["classes"]
    if len(probabilities) != len(classes):
        raise ExperimentalModelUnavailable("Model probability dimensions do not match its label vocabulary.")

    threshold = float(artifact["threshold"])
    ranked = sorted(
        ((str(classes[index]), float(probabilities[index])) for index in range(len(classes))),
        key=lambda item: (-item[1], item[0].casefold()),
    )
    selected = [
        {"skill": label, "score": round(score, 6)}
        for label, score in ranked if score >= threshold
    ]
    candidate = manifest["candidate"]
    return {
        "status": "EXPERIMENTAL_PREVIEW_ONLY",
        "task": EXPECTED_TASK,
        "model_name": candidate["model_name"],
        "model_version": candidate["model_version"],
        "artifact_sha256": artifact_hash,
        "threshold": threshold,
        "predicted_skill_count": len(selected),
        "predicted_skills": selected,
        "label_quality": "WEAK_SUPERVISION_NOT_HUMAN_VERIFIED",
        "production_eligible": False,
        "limitations": [
            "Developer-only experimental output; not approved for student, recruiter, interviewer, or placement decisions.",
            "Predictions are trained against weak-supervision consensus labels, not independent human ground truth.",
            "Do not interpret scores as calibrated probabilities of skill possession or hiring outcomes.",
            "The model vocabulary covers only 82.60% of test-label mentions in the Phase 6.13 evaluation.",
        ],
    }
