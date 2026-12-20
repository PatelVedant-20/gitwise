from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import (
    CurrentUser,
    DbSession,
    EnqueueDep,
    GitHubDep,
    PageOffset,
    RedisDep,
    RepoId,
    SettingsDep,
)
from app.api.responses import error_responses
from app.core.config import get_settings
from app.core.rate_limit import consume_import_quota, rate_limit
from app.models import RepoStatus
from app.schemas.common import Page
from app.schemas.repo import ImportResponse, RepoCreate, RepoListItem, RepoOut
from app.services import repos as repos_service

router = APIRouter(prefix="/repos", tags=["repos"])


@router.post(
    "",
    response_model=ImportResponse,
    status_code=202,
    dependencies=[Depends(rate_limit("import", get_settings().import_rate_limit, 60))],
    responses={
        200: {"model": ImportResponse, "description": "This commit is already indexed."},
        **error_responses(401, 403, 404, 422, 429, 502, 503),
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


@router.get("", response_model=Page[RepoListItem], responses=error_responses(401, 422))
async def list_repos(
    user: CurrentUser,
    session: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: PageOffset = 0,
) -> Page[RepoListItem]:
    """The signed-in user's repos, newest first, with their job, chunk count and languages."""
    repos, total = await repos_service.list_repos(session, user, limit, offset)
    return Page(
        items=repos,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{repo_id}", response_model=RepoListItem, responses=error_responses(401, 404, 422))
async def get_repo(repo_id: RepoId, user: CurrentUser, session: DbSession) -> RepoListItem:
    """One repo, with its job, chunk count, languages and description, like a list row."""
    return await repos_service.get_repo_detail(session, user, repo_id)


@router.delete(
    "/{repo_id}",
    status_code=204,
    dependencies=[Depends(rate_limit("repo_unlink", 30, 60))],
    responses=error_responses(401, 404, 422, 429),
)
async def remove_repo(repo_id: RepoId, user: CurrentUser, session: DbSession) -> Response:
    """Remove a repository from the caller's list.

    Only the caller's link is deleted. The indexed data is shared with other users and stays.
    Importing the same repository again adds it back.
    """
    await repos_service.unlink_repo(session, user, repo_id)
    return Response(status_code=204)
