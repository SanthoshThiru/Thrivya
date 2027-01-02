"""Validation of the Spring-controlled active model artifact manifest."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path


BASE = Path(__file__).resolve().parents[1]
DEFAULT_ARTIFACT_ROOT = BASE.parent / "backend" / "thrivya" / "model-artifacts"


class ActiveModelArtifactError(RuntimeError):
    """Raised when the active registry artifact cannot be safely used."""


def artifact_root() -> Path:
    configured = os.getenv("THRIVYA_MODEL_ARTIFACT_ROOT")
    root = Path(configured).expanduser() if configured else DEFAULT_ARTIFACT_ROOT
    try:
        return root.resolve(strict=True)
    except OSError as exc:
        raise ActiveModelArtifactError("Configured shared model artifact root is unavailable.") from exc


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_role_ranker_manifest(reference: dict) -> dict:
    if reference.get("task") != "role_recommendation_relevance":
        raise ActiveModelArtifactError("Active model task does not match role ranking.")
    if reference.get("model_name") != "onet_weighted_role_ranker":
        raise ActiveModelArtifactError("Active model name is not supported by the role ranker.")

    relative = str(reference.get("artifact_relative_path", "")).replace("\\", "/")
    if not relative or relative.startswith("/") or ".." in Path(relative).parts:
        raise ActiveModelArtifactError("Active model artifact path must be relative and remain inside the artifact root.")

    root = artifact_root()
    candidate = (root / relative).resolve()
    if not candidate.is_relative_to(root) or not candidate.is_file():
        raise ActiveModelArtifactError("Active model artifact is missing or outside the configured artifact root.")

    actual_hash = sha256_file(candidate)
    expected_hash = str(reference.get("artifact_sha256", "")).lower()
    if actual_hash != expected_hash:
        raise ActiveModelArtifactError("Active model artifact checksum does not match the Spring registry pointer.")

    try:
        manifest = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ActiveModelArtifactError("Role-ranker artifact must be a valid UTF-8 JSON manifest.") from exc

    expected_identity = {
        "task": reference["task"],
        "model_name": reference["model_name"],
        "model_version": reference["model_version"],
    }
    for key, expected in expected_identity.items():
        if manifest.get(key) != expected:
            raise ActiveModelArtifactError(f"Artifact manifest {key} does not match the active registry pointer.")

    weights = manifest.get("ranking_weights")
    required = {
        "profile_skill_overlap_percent",
        "technology_coverage_percent",
        "essential_coverage_percent",
    }
    if not isinstance(weights, dict) or set(weights) != required:
        raise ActiveModelArtifactError("Artifact manifest must define exactly the three supported ranking weights.")
    try:
        normalized = {key: float(weights[key]) for key in required}
    except (TypeError, ValueError) as exc:
        raise ActiveModelArtifactError("Ranking weights must be numeric.") from exc
    if any(value < 0 or value > 1 for value in normalized.values()) or abs(sum(normalized.values()) - 1.0) > 1e-9:
        raise ActiveModelArtifactError("Ranking weights must be between zero and one and sum to 1.0.")

    return {
        "registry_entry_id": int(reference["registry_entry_id"]),
        "task": reference["task"],
        "model_name": reference["model_name"],
        "model_version": reference["model_version"],
        "artifact_sha256": actual_hash,
        "ranking_weights": normalized,
        "ranking_method": manifest.get("ranking_method", "REGISTRY_CONFIGURED_COMPOSITE_RANKER"),
    }
