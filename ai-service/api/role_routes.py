
import psycopg

from fastapi import APIRouter, HTTPException

from schemas.role_schema import RoleRankRequest
from services.role_ranker import rank_roles
from services.active_model import ActiveModelArtifactError, load_role_ranker_manifest


router = APIRouter(
    prefix="/v1/roles",
    tags=["Roles"]
)


@router.post("/rank")
def rank_role_request(request: RoleRankRequest):

    try:

        if request.model_registry is None:
            return rank_roles(
                skills=request.skills,
                limit=request.limit,
                onet_soc_codes=request.onet_soc_codes
            )

        active = load_role_ranker_manifest(request.model_registry.model_dump())
        result = rank_roles(
            skills=request.skills,
            limit=request.limit,
            onet_soc_codes=request.onet_soc_codes,
            ranking_weights=active["ranking_weights"],
            ranking_method=active["ranking_method"],
        )
        result.update({
            "registry_entry_id": active["registry_entry_id"],
            "model_name": active["model_name"],
            "model_version": active["model_version"],
            "artifact_sha256": active["artifact_sha256"],
        })
        return result

    except ActiveModelArtifactError as exc:
        raise HTTPException(status_code=503, detail="The active role-ranking artifact is unavailable or invalid.") from exc

    except (RuntimeError, psycopg.Error) as exc:

        raise HTTPException(
            status_code=503,
            detail=(
                "The PostgreSQL occupation reference "
                "catalogue is unavailable."
            )
        ) from exc
