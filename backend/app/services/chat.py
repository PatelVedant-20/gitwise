"""One chat turn: find the relevant code, build the prompt, stream the answer, save it.

The work is split in two so errors land in the right place:

* `start_chat` runs before the response begins. Anything wrong with the request (no such
  repository, no such conversation) is an ordinary 404 with the standard error body. It saves
  the user's message and returns what the stream needs.
* `stream_chat` runs inside the response. A failure here cannot change the status code any
  more, so it becomes an `error` event, and the stream ends.

Server-sent events: `token` (repeated), then `citations`, then `done`; or `error` at any
point. Lines starting with `:` are heartbeats and are ignored by clients.
"""

import asyncio
import json
import logging
import re
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable
from contextlib import aclosing
from dataclasses import dataclass
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError
from app.models import ChatMessage, ChatSession, MessageRole, RepoSummary, User
from app.models.repository import RepoStatus
from app.schemas.chat import (
    CitationOut,
    CitationsEvent,
    DoneEvent,
    ErrorEvent,
    TokenEvent,
)
from app.services import repos as repos_service
from app.services.embeddings import EmbeddingProvider
from app.services.job_events import SessionMaker
from app.services.llm import LLMClient, LLMStream
from app.services.prompts import (
    BuiltPrompt,
    HistoryTurn,
    IncludedChunk,
    PromptBudget,
    RepoRef,
    build_chat_prompt,
)
from app.services.rerank import Scorer, rerank
from app.services.retrieval import hybrid_search
from app.services.throttle import ThrottleError

logger = logging.getLogger("app.chat")

HEARTBEAT_SECONDS = 15.0
SEARCH_LIMIT = 30
# Earlier messages loaded for the prompt. The prompt builder trims them to its token budget.
HISTORY_MESSAGES = 20
TITLE_CHARS = 80


class _Beat:
    """Yielded by `_with_heartbeats` when nothing arrived for a whole interval."""


BEAT = _Beat()


@dataclass(frozen=True)
class ChatStart:
    repo: RepoRef
    repo_id: int
    session_id: int
    question: str
    history: list[HistoryTurn]
    summary: str | None


async def start_chat(
    session: AsyncSession,
    user: User,
    repo_id: int,
    session_id: int | None,
    message: str,
) -> ChatStart:
    """Check access, find or create the conversation, and save the user's message."""
    repo = await repos_service.get_linked_repo(session, user, repo_id)
    if repo.status != RepoStatus.READY:
        raise AppError("repo_not_ready", "The repository is not indexed yet.", 409)

    history: list[HistoryTurn] = []
    if session_id is None:
        chat = ChatSession(user_id=user.id, repo_id=repo.id, title=message[:TITLE_CHARS])
        session.add(chat)
        await session.flush()
    else:
        # A conversation of someone else, or of another repository, looks like a missing one.
        found = await session.scalar(
            select(ChatSession).where(
                ChatSession.id == session_id,
                ChatSession.user_id == user.id,
                ChatSession.repo_id == repo.id,
            )
        )
        if found is None:
            raise AppError("not_found", "Conversation not found.", 404)
        chat = found
        rows = await session.scalars(
            select(ChatMessage)
            .where(ChatMessage.session_id == chat.id)
            .order_by(ChatMessage.id.desc())
            .limit(HISTORY_MESSAGES)
        )
        history = [HistoryTurn(m.role.value, m.content) for m in reversed(list(rows))]

    session.add(ChatMessage(session_id=chat.id, role=MessageRole.USER, content=message))
    summary = await session.scalar(
        select(RepoSummary.summary).where(RepoSummary.repo_id == repo.id)
    )
    await session.commit()  # Saved even if the answer fails: the question was asked
    return ChatStart(
        repo=RepoRef(repo.owner, repo.name, repo.commit_sha),
        repo_id=repo.id,
        session_id=chat.id,
        question=message,
        history=history,
        summary=summary,
    )


# ---- events ---------------------------------------------------------------------------------


def format_event(name: str, payload: Any) -> str:
    data = payload.model_dump_json() if hasattr(payload, "model_dump_json") else json.dumps(payload)
    return f"event: {name}\ndata: {data}\n\n"


def heartbeat() -> str:
    return ": heartbeat\n\n"


def error_event(code: str, message: str) -> str:
    return format_event("error", ErrorEvent(code=code, message=message))


# ---- citations (the strict first version; services/citations.py replaces it) ----------------

_CITATION = re.compile(r"\[([^\]\[\n:]+):L(\d+)-L(\d+)\]")


def citations_for(answer: str, included: list[IncludedChunk]) -> list[CitationOut]:
    """Citations in the answer that lie inside a range the model was actually shown."""
    found: dict[tuple[str, int, int], CitationOut] = {}
    for match in _CITATION.finditer(answer):
        path, start, end = match.group(1), int(match.group(2)), int(match.group(3))
        if start > end:
            continue
        if any(c.path == path and c.start_line <= start and end <= c.end_line for c in included):
            found.setdefault(
                (path, start, end), CitationOut(path=path, start_line=start, end_line=end)
            )
    return list(found.values())


# ---- the stream -----------------------------------------------------------------------------


async def _with_heartbeats[T](
    source: AsyncIterator[T], interval: float
) -> AsyncGenerator[T | _Beat]:
    """Pass items through, and yield BEAT whenever `interval` seconds go by without one."""
    pending: asyncio.Future[T] | None = None
    try:
        while True:
            if pending is None:
                pending = asyncio.ensure_future(anext(source))
            done, _ = await asyncio.wait({pending}, timeout=interval)
            if not done:
                yield BEAT
                continue
            finished, pending = pending, None
            try:
                item = finished.result()
            except StopAsyncIteration:
                return
            yield item
    finally:
        if pending is not None:
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)


async def _once[T](work: Awaitable[T]) -> AsyncIterator[T]:
    yield await work


@dataclass
class _Retrieved:
    prompt: BuiltPrompt


class Pipeline(Protocol):
    async def __call__(self) -> _Retrieved: ...


async def _prepare(
    start: ChatStart,
    maker: SessionMaker,
    embedder: EmbeddingProvider | None,
    settings: Settings,
    scorer: Scorer | None,
) -> _Retrieved:
    """Embed the question, search, rerank and build the prompt."""
    vector = None
    if embedder is not None:
        try:
            vector = await embedder.embed_query(start.question)
        except (ThrottleError, AppError) as exc:
            # Out of embedding quota or provider trouble: words alone still find code.
            logger.warning(
                "question not embedded; using text search only",
                extra={"repo_id": start.repo_id, "reason": type(exc).__name__},
            )
    fused = await hybrid_search(maker, start.repo_id, start.question, vector, SEARCH_LIMIT)
    ranked = await rerank(start.question, fused, settings, scorer)
    prompt = build_chat_prompt(
        repo=start.repo,
        question=start.question,
        chunks=[c.hit.hit for c in ranked.chunks],
        summary=start.summary,
        history=start.history,
        budget=PromptBudget(
            total=settings.chat_prompt_tokens,
            history=settings.chat_history_tokens,
            summary=settings.chat_summary_tokens,
        ),
    )
    logger.info(
        "chat prompt built",
        extra={
            "repo_id": start.repo_id,
            "found": len(fused),
            "reranked": ranked.reranked,
            "excerpts": len(prompt.included),
            "dropped": prompt.dropped_chunks,
            "tokens": prompt.tokens,
            "vector": vector is not None,
        },
    )
    return _Retrieved(prompt)


async def stream_chat(
    start: ChatStart,
    *,
    maker: SessionMaker,
    llm: LLMClient,
    embedder: EmbeddingProvider | None,
    settings: Settings,
    scorer: Scorer | None = None,
    heartbeat_seconds: float = HEARTBEAT_SECONDS,
) -> AsyncIterator[str]:
    """The SSE text for one answer. Closing this generator cancels the model request."""
    stream: LLMStream | None = None
    try:
        retrieved: _Retrieved | None = None
        preparing = _once(_prepare(start, maker, embedder, settings, scorer))
        async with aclosing(_with_heartbeats(preparing, heartbeat_seconds)) as beats:
            async for item in beats:
                if isinstance(item, _Beat):
                    yield heartbeat()
                else:
                    retrieved = item
        assert retrieved is not None
        prompt = retrieved.prompt

        stream = llm.complete_stream(prompt.messages)
        parts: list[str] = []
        async with aclosing(_with_heartbeats(aiter(stream), heartbeat_seconds)) as pieces:
            async for piece in pieces:
                if isinstance(piece, _Beat):
                    yield heartbeat()
                    continue
                parts.append(piece)
                yield format_event("token", TokenEvent(text=piece))

        answer = "".join(parts)
        if not answer.strip():
            raise AppError("llm_unavailable", "The AI assistant is not available right now.", 503)
        citations = citations_for(answer, prompt.included)
        usage = stream.usage
        model = stream.model or ""
        async with maker() as session:
            saved = ChatMessage(
                session_id=start.session_id,
                role=MessageRole.ASSISTANT,
                content=answer,
                citations=[c.model_dump() for c in citations],
                model=model,
                tokens_in=usage.tokens_in,
                tokens_out=usage.tokens_out,
            )
            session.add(saved)
            await session.commit()
            message_id = saved.id
        yield format_event("citations", CitationsEvent(citations=citations))
        yield format_event(
            "done",
            DoneEvent(
                session_id=start.session_id,
                message_id=message_id,
                model=model,
                tokens_in=usage.tokens_in,
                tokens_out=usage.tokens_out,
            ),
        )
    except AppError as exc:
        logger.warning("chat failed", extra={"repo_id": start.repo_id, "code": exc.code})
        yield error_event(exc.code, exc.message)
    except Exception:
        logger.exception("chat failed unexpectedly", extra={"repo_id": start.repo_id})
        yield error_event("internal_error", "Something went wrong. Please try again.")
    finally:
        # Also runs when the client disconnects (the generator is closed or cancelled): stop
        # paying for tokens nobody will read.
        if stream is not None:
            try:
                await asyncio.shield(stream.aclose())
            except Exception:
                logger.debug("closing the model stream failed", exc_info=True)
