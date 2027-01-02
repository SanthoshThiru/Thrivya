"""Developer-only preview endpoint for the quarantined Phase 6.13 model."""
import logging

from fastapi import APIRouter, HTTPException

from schemas.jd_model_preview_schema import ExperimentalJDSkillPreviewRequest
from services.experimental_jd_skill_model import (
    ExperimentalModelUnavailable,
    predict_experimental_jd_skills,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/jobs/skills", tags=["Experimental JD Skill Model"])


@router.post("/experimental-preview")
def experimental_jd_skill_preview(request: ExperimentalJDSkillPreviewRequest):
    try:
        return predict_experimental_jd_skills(request.title, request.description)
    except ExperimentalModelUnavailable as exc:
        # Keep internal paths, hashes, and deserialization details out of HTTP responses.
        logger.warning("Experimental JD skill preview unavailable: %s", exc)
        raise HTTPException(
            status_code=503,
            detail="Experimental JD skill preview is unavailable or disabled. It is not a production inference endpoint.",
        ) from exc
