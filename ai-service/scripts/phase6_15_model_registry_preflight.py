from __future__ import annotations

"""Phase 6.15: controlled model-registry preflight.

This phase prepares a provenance- and checksum-bound candidate manifest for
review. It deliberately does NOT register, approve, activate, deploy, or copy
the Phase 6.13 experimental artifact into the shared deployment directory.
The Phase 6.14 release gates currently block those actions.
"""

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any

AI_DIR = Path(__file__).resolve().parents[1]
DEFAULT_ARTIFACT = AI_DIR / "artifacts" / "phase6_13_jd_skill_consensus_model.joblib"
DEFAULT_PHASE613 = AI_DIR / "reports" / "phase6_13_jd_skill_consensus_model_metrics.json"
DEFAULT_PHASE614 = AI_DIR / "reports" / "phase6_14_model_error_robustness_release_gates.json"
DEFAULT_PREFLIGHT = AI_DIR / "reports" / "phase6_15_model_registry_preflight.json"
DEFAULT_MANIFEST = AI_DIR / "reports" / "phase6_15_candidate_registry_manifest.json"

EXPECTED_PHASE613_STATUS = "EXPERIMENTAL_MODEL_TRAINED_AND_COMPARED_ON_WEAK_SUPERVISION_LABELS"
EXPECTED_PHASE614_STATUS = "DIAGNOSTICS_COMPLETED_RELEASE_BLOCKED"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path: Path, description: str) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"{description} not found: {path}")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{description} is not valid JSON: {path}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{description} must contain a JSON object")
    return value


def build_registry_preflight(
    artifact_path: Path,
    phase613_report_path: Path,
    phase614_report_path: Path,
) -> tuple[dict[str, Any], dict[str, Any]]:
    phase613 = read_json(phase613_report_path, "Phase 6.13 metrics report")
    phase614 = read_json(phase614_report_path, "Phase 6.14 release-gate report")

    if phase613.get("phase") != "6.13" or phase613.get("status") != EXPECTED_PHASE613_STATUS:
        raise ValueError("Phase 6.13 report is missing or has an unexpected status")
    if phase614.get("phase") != "6.14" or phase614.get("status") != EXPECTED_PHASE614_STATUS:
        raise ValueError("Phase 6.14 report is missing or has an unexpected status")
    if not artifact_path.is_file():
        raise FileNotFoundError(f"Phase 6.13 model artifact not found: {artifact_path}")

    artifact_hash = sha256_file(artifact_path)
    expected_artifact_hash = str(phase614.get("inputs", {}).get("artifact_sha256", "")).lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected_artifact_hash):
        raise ValueError("Phase 6.14 report does not contain a valid artifact SHA-256")
    if artifact_hash != expected_artifact_hash:
        raise ValueError("Phase 6.13 artifact checksum does not match the Phase 6.14 diagnostic report")

    phase613_hash = sha256_file(phase613_report_path)
    expected_phase613_hash = str(phase614.get("inputs", {}).get("phase6_13_report_sha256", "")).lower()
    if phase613_hash != expected_phase613_hash:
        raise ValueError("Phase 6.13 report checksum does not match the Phase 6.14 diagnostic report")

    label_type = str(phase613.get("label_type", "")).upper()
    if "WEAK_SUPERVISION" not in label_type or "NOT HUMAN_VERIFIED" not in label_type:
        raise ValueError("Phase 6.13 report must explicitly identify weak, non-human-verified labels")

    model_name = str(phase613.get("model_name", "")).strip()
    if not model_name:
        raise ValueError("Phase 6.13 model_name is missing")

    coverage = float(
        phase613.get("dataset", {}).get("test_label_coverage_in_model_vocabulary", 0.0)
    )
    if not 0.0 <= coverage <= 1.0:
        raise ValueError("Phase 6.13 test-label vocabulary coverage is invalid")

    gates = phase614.get("release_gates")
    if not isinstance(gates, list) or not gates:
        raise ValueError("Phase 6.14 release_gates are missing")
    gate_status = {
        str(item.get("gate")): str(item.get("status")).upper()
        for item in gates
        if isinstance(item, dict) and item.get("gate")
    }
    required_gates = (
        "phase6_13_artifact_and_prediction_integrity",
        "weak_label_provenance_disclosed",
        "formatting_robustness",
        "test_label_vocabulary_coverage_at_least_95_percent",
        "independent_human_ground_truth_available",
        "production_activation",
    )
    missing = [name for name in required_gates if name not in gate_status]
    if missing:
        raise ValueError("Phase 6.14 report is missing required gates: " + ", ".join(missing))

    # Even if a future report marks a gate as PASS, the candidate must not be
    # treated as human-validated unless a separate human-ground-truth gate passes.
    blocking = [name for name in required_gates if gate_status[name] != "PASS"]
    if coverage < 0.95 and "test_label_vocabulary_coverage_at_least_95_percent" not in blocking:
        blocking.append("test_label_vocabulary_coverage_at_least_95_percent")

    model_version = "phase6_13_" + artifact_hash[:12]
    try:
        source_artifact_relative_path = artifact_path.resolve().relative_to(AI_DIR.resolve()).as_posix()
    except ValueError:
        source_artifact_relative_path = artifact_path.name
    metrics = phase613.get("phase6_13_test_metrics_against_weak_consensus_labels", {})
    manifest = {
        "manifest_schema_version": "1.0",
        "phase": "6.15",
        "candidate": {
            "task": "jd_skill_extraction",
            "model_name": model_name,
            "model_version": model_version,
            "algorithm": phase613.get("algorithm"),
            "label_type": "WEAK_SUPERVISION_NOT_HUMAN_VERIFIED",
            "source_artifact": artifact_path.name,
            "source_artifact_sha256": artifact_hash,
            "source_artifact_relative_path": source_artifact_relative_path,
            "phase6_13_report_sha256": phase613_hash,
            "phase6_14_report_sha256": sha256_file(phase614_report_path),
            "test_record_count": int(phase613.get("dataset", {}).get("split_counts", {}).get("test", 0)),
            "model_label_count": int(phase613.get("dataset", {}).get("retained_model_label_count", 0)),
            "test_label_vocabulary_coverage": coverage,
            "weak_label_metrics": metrics,
        },
        "governance": {
            "candidate_manifest_only": True,
            "registry_registration_allowed": False,
            "approval_allowed": False,
            "activation_allowed": False,
            "deployment_allowed": False,
            "human_ground_truth_verified": gate_status["independent_human_ground_truth_available"] == "PASS",
            "release_gates": gate_status,
            "blocking_gates": blocking,
            "reason": (
                "Current blocked gates: " + (", ".join(blocking) if blocking else "none")
                + ". This phase is a manifest-only preflight; it never registers, approves, "
                "activates or deploys a model. Weak-supervision labels alone do not establish "
                "human-ground-truth model quality."
            ),
        },
        "java_registry_compatibility": {
            "existing_registry_workflow": "Spring Boot Placement Cell model registry",
            "registration_payload_generated": False,
            "evaluation_report_id": None,
            "comparison_id": None,
            "note": (
                "Do not submit this JD-skill model to the existing Java registry yet. "
                "A persisted evaluation report and a qualifying comparison are required; "
                "the current Phase 6.13/6.14 evidence is weak-label-only and the release gates are blocked."
            ),
        },
    }

    preflight = {
        "phase": "6.15",
        "status": "REGISTRY_PREFLIGHT_COMPLETED_CANDIDATE_QUARANTINED",
        "candidate_model": model_name,
        "candidate_model_version": model_version,
        "artifact_sha256_verified": True,
        "phase6_13_report_sha256_verified": True,
        "phase6_14_gate_report_status": phase614.get("status"),
        "registry_registration_allowed": False,
        "approval_allowed": False,
        "activation_allowed": False,
        "deployment_allowed": False,
        "blocking_gates": blocking,
        "test_label_vocabulary_coverage": coverage,
        "human_ground_truth_verified": manifest["governance"]["human_ground_truth_verified"],
        "outputs": {
            "candidate_manifest": str(DEFAULT_MANIFEST),
            "preflight_report": str(DEFAULT_PREFLIGHT),
        },
        "safety": {
            "model_trained": False,
            "artifact_modified": False,
            "artifact_copied_to_deployment_root": False,
            "database_modified": False,
            "taxonomy_modified": False,
            "model_registered": False,
            "model_approved": False,
            "model_activated": False,
            "model_deployed": False,
        },
    }
    return preflight, manifest


def run(
    artifact_path: Path = DEFAULT_ARTIFACT,
    phase613_report_path: Path = DEFAULT_PHASE613,
    phase614_report_path: Path = DEFAULT_PHASE614,
    preflight_path: Path = DEFAULT_PREFLIGHT,
    manifest_path: Path = DEFAULT_MANIFEST,
    overwrite: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    outputs = [preflight_path, manifest_path]
    existing = [str(path) for path in outputs if path.exists()]
    if existing and not overwrite:
        raise FileExistsError(
            "Phase 6.15 outputs already exist: " + ", ".join(existing)
            + ". Back them up and rerun with --overwrite intentionally."
        )

    preflight, manifest = build_registry_preflight(
        artifact_path, phase613_report_path, phase614_report_path
    )
    preflight["outputs"] = {
        "candidate_manifest": str(manifest_path),
        "preflight_report": str(preflight_path),
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    preflight_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    preflight_path.write_text(
        json.dumps(preflight, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return preflight, manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", type=Path, default=DEFAULT_ARTIFACT)
    parser.add_argument("--phase613-report", type=Path, default=DEFAULT_PHASE613)
    parser.add_argument("--phase614-report", type=Path, default=DEFAULT_PHASE614)
    parser.add_argument("--preflight-output", type=Path, default=DEFAULT_PREFLIGHT)
    parser.add_argument("--manifest-output", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()

    preflight, manifest = run(
        args.artifact,
        args.phase613_report,
        args.phase614_report,
        args.preflight_output,
        args.manifest_output,
        args.overwrite,
    )
    print("THRIVYA Phase 6.15 controlled model-registry preflight")
    print(f"Candidate: {preflight['candidate_model']} ({preflight['candidate_model_version']})")
    print(f"Artifact checksum verified: {preflight['artifact_sha256_verified']}")
    print(f"Test-label vocabulary coverage: {preflight['test_label_vocabulary_coverage']:.2%}")
    print(f"Status: {preflight['status']}")
    print(f"Blocking gates: {', '.join(preflight['blocking_gates']) or 'none'}")
    print(f"Candidate manifest: {args.manifest_output}")
    print(f"Preflight report: {args.preflight_output}")
    print("No model was registered, approved, activated or deployed; no database/taxonomy was modified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
