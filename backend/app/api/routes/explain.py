"""Ask for a short explanation of one file."""

from fastapi import APIRouter, Depends

from app.api.deps import CurrentUser, DbSession, LlmDep, RepoId, SettingsDep
from app.api.responses import error_responses
from app.core.config import get_settings
from app.core.rate_limit import rate_limit
from app.schemas.explain import ExplainOut, ExplainRequest
from app.services import explain as explain_service

router = APIRouter(prefix="/repos", tags=["explain"])

_settings = get_settings()


@router.post(
    "/{repo_id}/explain",
    response_model=ExplainOut,
    dependencies=[Depends(rate_limit("explain", _settings.explain_rate_limit, 60))],
    responses=error_responses(401, 404, 422, 429, 503),
)
async def explain_file(
    repo_id: RepoId,
    body: ExplainRequest,
    user: CurrentUser,
    session: DbSession,
    settings: SettingsDep,
    llm: LlmDep,
) -> ExplainOut:
    """A few sentences on what a file does, from its indexed text and measured numbers.

    The first request for a file calls the model; later ones are answered from the database.
    Only repositories in the caller's own list can be used; others are 404.
    """
    return await explain_service.explain_file(session, llm, settings, user, repo_id, body.path)
