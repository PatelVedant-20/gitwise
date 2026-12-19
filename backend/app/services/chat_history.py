"""Read a user's saved conversations. Everything is scoped to the caller and their repo link."""

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models import ChatMessage, ChatSession, User
from app.schemas.chat import ChatHistoryOut, ChatMessageOut, ChatSessionOut, CitationOut
from app.schemas.common import Page
from app.services import repos as repos_service

UNTITLED = "New chat"


def _session_out(chat: ChatSession, last_message_at: datetime | None) -> ChatSessionOut:
    return ChatSessionOut(
        id=chat.id,
        title=chat.title or UNTITLED,
        created_at=chat.created_at,
        last_message_at=last_message_at or chat.created_at,
    )


async def list_sessions(
    session: AsyncSession, user: User, repo_id: int, limit: int, offset: int
) -> Page[ChatSessionOut]:
    """The user's conversations about one repo, most recently active first."""
    repo = await repos_service.get_linked_repo(session, user, repo_id)
    mine = (ChatSession.user_id == user.id) & (ChatSession.repo_id == repo.id)
    total = await session.scalar(select(func.count()).select_from(ChatSession).where(mine))
    last = (
        select(func.max(ChatMessage.created_at))
        .where(ChatMessage.session_id == ChatSession.id)
        .scalar_subquery()
    )
    rows = await session.execute(
        select(ChatSession, last)
        .where(mine)
        .order_by(func.coalesce(last, ChatSession.created_at).desc(), ChatSession.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return Page(
        items=[_session_out(chat, at) for chat, at in rows],
        total=total or 0,
        limit=limit,
        offset=offset,
    )


async def get_history(
    session: AsyncSession, user: User, repo_id: int, session_id: int
) -> ChatHistoryOut:
    """A conversation's messages. Someone else's, or another repo's, is a plain 404."""
    repo = await repos_service.get_linked_repo(session, user, repo_id)
    chat = await session.scalar(
        select(ChatSession).where(
            ChatSession.id == session_id,
            ChatSession.user_id == user.id,
            ChatSession.repo_id == repo.id,
        )
    )
    if chat is None:
        raise AppError("not_found", "Conversation not found.", 404)
    rows = list(
        await session.scalars(
            select(ChatMessage).where(ChatMessage.session_id == chat.id).order_by(ChatMessage.id)
        )
    )
    messages = [
        ChatMessageOut(
            id=m.id,
            role=m.role.value,
            content=m.content,
            citations=[CitationOut(**c) for c in (m.citations or [])],
            created_at=m.created_at,
        )
        for m in rows
    ]
    last = rows[-1].created_at if rows else None
    return ChatHistoryOut(session=_session_out(chat, last), messages=messages)
