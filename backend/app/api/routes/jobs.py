from fastapi import APIRouter

from app.api.deps import CurrentUser, DbSession
from app.api.responses import error_responses
from app.schemas.repo import JobOut
from app.services import repos as repos_service

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("/{job_id}", response_model=JobOut, responses=error_responses(401, 404, 422))
async def get_job(job_id: int, user: CurrentUser, session: DbSession) -> JobOut:
    """Stage, progress (0 to 100) and error of an import."""
    job = await repos_service.get_job(session, user, job_id)
    return JobOut.model_validate(job)
