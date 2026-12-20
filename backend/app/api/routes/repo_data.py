"""Read an indexed repository: its tree, files, dependency graph and analysis."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import CurrentUser, DbSession, EnqueueAnalysisDep, RedisDep, RepoId
from app.api.responses import error_responses
from app.core.config import get_settings
from app.core.rate_limit import rate_limit
from app.schemas.architecture import ArchitectureOut
from app.schemas.views import (
    AnalysisOut,
    AnalysisRunOut,
    FileOut,
    GraphOut,
    SummaryOut,
    TreeOut,
)
from app.services import analysis_run, repo_views

router = APIRouter(prefix="/repos", tags=["repo data"])

_settings = get_settings()
# One bucket for all four reads: a page that loads them together counts four.
_read_limit = Depends(rate_limit("repo_read", _settings.read_rate_limit, 60))


@router.get(
    "/{repo_id}/tree",
    response_model=TreeOut,
    dependencies=[_read_limit],
    responses=error_responses(401, 404, 422, 429),
)
async def get_tree(repo_id: RepoId, user: CurrentUser, session: DbSession) -> TreeOut:
    """The folder tree with lines of code and complexity per file and folder."""
    return await repo_views.get_tree(session, user, repo_id)


@router.get(
    "/{repo_id}/files",
    response_model=FileOut,
    dependencies=[_read_limit],
    responses=error_responses(401, 404, 422, 429),
)
async def get_file(
    repo_id: RepoId,
    user: CurrentUser,
    session: DbSession,
    path: Annotated[str, Query(min_length=1, max_length=1024, description="Path in the repo.")],
) -> FileOut:
    """One file's text and language. Files over the indexing limits are not available."""
    return await repo_views.get_file(session, user, repo_id, path)


@router.get(
    "/{repo_id}/graph",
    response_model=GraphOut,
    dependencies=[_read_limit],
    responses=error_responses(401, 404, 422, 429),
)
async def get_graph(
    repo_id: RepoId,
    user: CurrentUser,
    session: DbSession,
    depth: Annotated[int, Query(ge=1, le=5, description="Folder levels per node.")] = 1,
    expand: Annotated[
        list[str],
        Query(max_length=50, description='Folders to show as single files. "(root)" is allowed.'),
    ] = [],  # noqa: B006 - FastAPI copies query defaults, and it is never mutated
    external: Annotated[bool, Query(description="Include external packages.")] = False,
) -> GraphOut:
    """Imports between folders. Expand a folder to see its files instead."""
    return await repo_views.get_graph(
        session, user, repo_id, depth=depth, expand=expand, include_external=external
    )


@router.get(
    "/{repo_id}/architecture",
    response_model=ArchitectureOut,
    dependencies=[_read_limit],
    responses=error_responses(401, 404, 422, 429),
)
async def get_architecture(
    repo_id: RepoId, user: CurrentUser, session: DbSession
) -> ArchitectureOut:
    """Module groups and how they depend on each other. The groups and connections come from
    the dependency graph; `source` says whether a model or the folder names wrote the labels."""
    return await repo_views.get_architecture(session, user, repo_id)


@router.get(
    "/{repo_id}/summary",
    response_model=SummaryOut,
    dependencies=[_read_limit],
    responses=error_responses(401, 404, 422, 429),
)
async def get_summary(repo_id: RepoId, user: CurrentUser, session: DbSession) -> SummaryOut:
    """What the repository is, its stack and how to run it. The stack and steps come from the
    manifests; only the overview is written by a model, and may be `missing`."""
    return await repo_views.get_summary(session, user, repo_id)


@router.get(
    "/{repo_id}/analysis",
    response_model=AnalysisOut,
    dependencies=[_read_limit],
    responses=error_responses(401, 404, 422, 429),
)
async def get_analysis(
    repo_id: RepoId, user: CurrentUser, session: DbSession, redis: RedisDep
) -> AnalysisOut:
    """Commit history, complexity, hotspots and risks. A part is null until it is computed."""
    return await repo_views.get_analysis(session, redis, user, repo_id)


@router.post(
    "/{repo_id}/analysis",
    response_model=AnalysisRunOut,
    status_code=202,
    dependencies=[Depends(rate_limit("analysis_run", _settings.analysis_rate_limit, 3600))],
    responses=error_responses(401, 404, 409, 422, 429, 503),
)
async def rerun_analysis(
    repo_id: RepoId,
    response: Response,
    user: CurrentUser,
    session: DbSession,
    redis: RedisDep,
    enqueue: EnqueueAnalysisDep,
) -> AnalysisRunOut:
    """Recompute the analysis in the background. Poll `GET` for `run.state`."""
    state = await analysis_run.request_rerun(session, redis, enqueue, user, repo_id)
    return AnalysisRunOut(repo_id=repo_id, run=state)
