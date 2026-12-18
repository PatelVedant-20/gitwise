from fastapi import APIRouter, Depends, Response

from app.api.deps import CurrentUser, DbSession, EnqueueDep, GitHubDep, RedisDep, SettingsDep
from app.api.responses import error_responses
from app.core.config import get_settings
from app.core.rate_limit import consume_import_quota, rate_limit
from app.models import RepoStatus
from app.schemas.repo import ImportResponse, RepoCreate, RepoOut
from app.services import repos as repos_service

router = APIRouter(prefix="/repos", tags=["repos"])


@router.post(
    "",
    response_model=ImportResponse,
    status_code=202,
    dependencies=[Depends(rate_limit("import", get_settings().import_rate_limit, 60))],
    responses={
        200: {"model": ImportResponse, "description": "This commit is already indexed."},
        **error_responses(401, 403, 404, 409, 422, 429, 502, 503),
    },
)
async def import_repo(
    body: RepoCreate,
    response: Response,
    user: CurrentUser,
    session: DbSession,
    github: GitHubDep,
    enqueue: EnqueueDep,
    redis: RedisDep,
    settings: SettingsDep,
) -> ImportResponse:
    """Queue an import of a public GitHub repository at its latest commit.

    Returns 202 with the job to follow, or 200 when that commit is already indexed.
    """
    await consume_import_quota(redis, user.id, settings.daily_import_quota)
    result = await repos_service.import_repo(session, github, enqueue, settings, user, body)
    if result.repo.status == RepoStatus.READY:
        response.status_code = 200
    return ImportResponse(
        job_id=result.job.id, repo_id=result.repo.id, repo=RepoOut.model_validate(result.repo)
    )
