"""Ask a question about an indexed repository and stream the answer."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import (
    CurrentUser,
    DbSession,
    EmbedderDep,
    LlmDep,
    PageOffset,
    RepoId,
    SessionId,
    SessionMakerDep,
    SettingsDep,
)
from app.api.responses import EventStreamResponse, error_responses
from app.core.config import get_settings
from app.core.rate_limit import rate_limit
from app.schemas.chat import ChatHistoryOut, ChatRequest, ChatSessionOut
from app.schemas.common import Page
from app.services import chat as chat_service
from app.services import chat_history

router = APIRouter(prefix="/repos", tags=["chat"])

_settings = get_settings()


@router.post(
    "/{repo_id}/chat",
    response_class=EventStreamResponse,
    dependencies=[Depends(rate_limit("chat", _settings.chat_rate_limit, 60))],
    responses={
        200: {
            "description": (
                "A `text/event-stream`. Events, in order: `token` (repeated; `TokenEvent`), "
                "then `citations` (`CitationsEvent`) and `done` (`DoneEvent`). At any point the "
                "stream may instead end with `error` (`ErrorEvent`; switch on `code`, for "
                "example `llm_rate_limited` or `llm_unavailable`). Lines starting with `:` are "
                "heartbeats. Citations hold only ranges the model was shown."
            ),
        },
        **error_responses(401, 404, 409, 422, 429),
    },
)
async def chat(
    repo_id: RepoId,
    body: ChatRequest,
    user: CurrentUser,
    session: DbSession,
    maker: SessionMakerDep,
    settings: SettingsDep,
    llm: LlmDep,
    embedder: EmbedderDep,
) -> EventStreamResponse:
    """Answer a question from the repository's code. Needs `Authorization: Bearer`.

    Only repositories in the caller's own list can be asked about; others are 404.
    """
    start = await chat_service.start_chat(session, user, repo_id, body.session_id, body.message)
    return EventStreamResponse(
        chat_service.stream_chat(start, maker=maker, llm=llm, embedder=embedder, settings=settings),
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


_read_limit = Depends(rate_limit("repo_read", _settings.read_rate_limit, 60))


@router.get(
    "/{repo_id}/chat/sessions",
    response_model=Page[ChatSessionOut],
    dependencies=[_read_limit],
    responses=error_responses(401, 404, 422, 429),
)
async def list_chat_sessions(
    repo_id: RepoId,
    user: CurrentUser,
    session: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: PageOffset = 0,
) -> Page[ChatSessionOut]:
    """The caller's conversations about this repository, most recent first.

    The title is the first question. Only repositories in the caller's own list are available.
    """
    return await chat_history.list_sessions(session, user, repo_id, limit, offset)


@router.get(
    "/{repo_id}/chat/sessions/{session_id}/messages",
    response_model=ChatHistoryOut,
    dependencies=[_read_limit],
    responses=error_responses(401, 404, 422, 429),
)
async def get_chat_messages(
    repo_id: RepoId, session_id: SessionId, user: CurrentUser, session: DbSession
) -> ChatHistoryOut:
    """One of the caller's conversations with all its messages, oldest first."""
    return await chat_history.get_history(session, user, repo_id, session_id)
