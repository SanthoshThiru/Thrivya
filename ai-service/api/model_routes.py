"""Read-only model registry endpoint."""

from fastapi import APIRouter

from services.model_registry import get_model_registry
from services.active_model import ActiveModelArtifactError, load_role_ranker_manifest
from schemas.role_schema import ActiveModelReference
from fastapi import HTTPException

router = APIRouter(prefix="/v1/models", tags=["Model Registry"])


@router.get("")
def list_models():
    """Return deployed model versions and artifact fingerprints."""
    return get_model_registry()


@router.post("/validate-active")
def validate_active_model(reference: ActiveModelReference):
    """Verify that Python can read the same active role-ranker artifact as Spring."""
    try:
        active = load_role_ranker_manifest(reference.model_dump())
        return {"status": "ready", "model": active}
    except ActiveModelArtifactError as exc:
        raise HTTPException(status_code=503, detail="Active model artifact validation failed.") from exc
