"""POST /repos/{id}/chat with a fake model and embedder over a real database.

The search runs two queries at once on separate connections, so the data is committed (a
rolled back test transaction would be invisible to them). Every test deletes what it made.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from redis.asyncio import Redis
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import get_embedder, get_llm, get_session_maker
from app.core.config import get_settings
from app.db.session import get_db
from app.models import ChatMessage, ChatSession, Repository, User, UserRepo
from app.services import chat as chat_service
from app.services.llm import LLMClient
from app.services.throttle import ThrottleError
from tests.chunks import seed_repo
from tests.fake_embeddings import FakeEmbeddingProvider
from tests.fake_llm import (
    FakeCompleter,
    bad_request_error,
    chunk,
    rate_limit_error,
    unavailable_error,
)
from tests.tokens import auth_headers

Factory = async_sessionmaker[AsyncSession]

PRIMARY = "gemini/fake-pro"
FALLBACK = "groq/fake-fast"
CODE = [
    "def verify_password(password, hashed):\n    return check(password, hashed)",
    "def reset_password_email(user):\n    return render('password reset')",
    "def unrelated_helper():\n    return 42",
]
ANSWER = (
    "It checks the password [app/module.py:L1-L1]. "
    "Another claim [app/module.py:L40-L50] and a made-up file [nope.py:L1-L1]."
)
# What is stored once the invented citations are removed (the first one is real).
CLEANED = "It checks the password [app/module.py:L1-L1]. Another claim and a made-up file."
ME = auth_headers(github_id=701, login="me")
OTHER = auth_headers(github_id=702, login="other")


def stream_of(text: str, size: int = 12) -> tuple[list[Any], None]:
    pieces = [text[i : i + size] for i in range(0, len(text), size)]
    return [chunk(p) for p in pieces] + [chunk(None, usage=(120, 30))], None


def events(body: str) -> list[tuple[str, Any]]:
    """The (name, data) of each event in an SSE body. Comment lines are skipped."""
    found: list[tuple[str, Any]] = []
    for block in body.split("\n\n"):
        lines = [line for line in block.split("\n") if line and not line.startswith(":")]
        if not lines:
            continue
        name = next(line[7:] for line in lines if line.startswith("event: "))
        data = next(line[6:] for line in lines if line.startswith("data: "))
        found.append((name, json.loads(data)))
    return found


@dataclass
class World:
    me: int
    other: int
    repo_id: int
    other_repo_id: int
    pending_repo_id: int
    completer: FakeCompleter
    embedder: FakeEmbeddingProvider
    factory: Factory


@pytest.fixture
async def world(app: FastAPI, session_factory: Factory) -> AsyncIterator[World]:
    completer = FakeCompleter(
        {
            PRIMARY: stream_of(ANSWER),
            FALLBACK: stream_of("From the fallback [app/module.py:L2-L2]."),
        }
    )
    settings = get_settings().model_copy(update={"llm_model": PRIMARY, "llm_fallback": FALLBACK})
    embedder = FakeEmbeddingProvider()

    async def real_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = real_db
    app.dependency_overrides[get_session_maker] = lambda: session_factory
    app.dependency_overrides[get_llm] = lambda: LLMClient(settings=settings, completer=completer)
    app.dependency_overrides[get_embedder] = lambda: embedder

    async with session_factory() as session:
        me = User(github_id=701, login="me")
        other = User(github_id=702, login="other")
        session.add_all([me, other])
        await session.flush()
        mine = await seed_repo(session, "chat-mine", CODE)
        theirs = await seed_repo(session, "chat-theirs", CODE)
        pending = await seed_repo(session, "chat-pending", CODE)
        pending_repo = await session.get(Repository, pending.repo_id)
        assert pending_repo is not None
        pending_repo.status = pending_repo.status.__class__.INDEXING
        session.add_all(
            [
                UserRepo(user_id=me.id, repo_id=mine.repo_id),
                UserRepo(user_id=me.id, repo_id=pending.repo_id),
                UserRepo(user_id=other.id, repo_id=theirs.repo_id),
            ]
        )
        await session.commit()
        ids = World(
            me.id,
            other.id,
            mine.repo_id,
            theirs.repo_id,
            pending.repo_id,
            completer,
            embedder,
            session_factory,
        )
    yield ids
    async with session_factory() as session:
        await session.execute(
            delete(Repository).where(
                Repository.id.in_([ids.repo_id, ids.other_repo_id, ids.pending_repo_id])
            )
        )
        await session.execute(delete(User).where(User.id.in_([ids.me, ids.other])))
        await session.commit()


async def ask(
    client: AsyncClient, repo_id: int, message: str = "How is the password checked?", **extra: Any
) -> Any:
    return await client.post(
        f"/api/v1/repos/{repo_id}/chat", json={"message": message, **extra}, headers=ME
    )


async def count(factory: Factory, model: Any, *where: Any) -> int:
    async with factory() as session:
        return int(await session.scalar(select(func.count()).select_from(model).where(*where)) or 0)


# ---- the happy path --------------------


async def test_the_answer_streams_as_token_citations_done_in_order(
    client: AsyncClient, world: World
) -> None:
    response = await ask(client, world.repo_id)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"

    got = events(response.text)
    names = [name for name, _ in got]
    assert names[-2:] == ["citations", "done"] and set(names[:-2]) == {"token"}
    assert len(names) > 4  # Streamed in pieces, not in one lump
    # The client saw the raw text stream; `done` carries the checked text to replace it with.
    assert "".join(data["text"] for name, data in got if name == "token") == ANSWER
    assert got[-1][1]["content"] == CLEANED

    # Only the range the model was shown is cited; the invented ones are not.
    assert got[-2][1] == {"citations": [{"path": "app/module.py", "start_line": 1, "end_line": 1}]}
    done = got[-1][1]
    assert done["model"] == PRIMARY and (done["tokens_in"], done["tokens_out"]) == (120, 30)


async def test_the_question_and_the_answer_are_saved(client: AsyncClient, world: World) -> None:
    response = await ask(client, world.repo_id, "How is the password checked?")
    done = events(response.text)[-1][1]
    async with world.factory() as session:
        messages = list(
            await session.scalars(
                select(ChatMessage)
                .where(ChatMessage.session_id == done["session_id"])
                .order_by(ChatMessage.id)
            )
        )
        chat = await session.get(ChatSession, done["session_id"])
    assert [m.role.value for m in messages] == ["user", "assistant"]
    user_message, answer = messages
    assert user_message.content == "How is the password checked?"
    assert answer.id == done["message_id"] and answer.content == CLEANED
    assert answer.citations == [{"path": "app/module.py", "start_line": 1, "end_line": 1}]
    assert (answer.model, answer.tokens_in, answer.tokens_out) == (PRIMARY, 120, 30)
    assert chat is not None and chat.user_id == world.me and chat.repo_id == world.repo_id
    assert chat.title == "How is the password checked?"


async def test_the_prompt_the_model_gets_has_the_question_and_the_found_code(
    client: AsyncClient, world: World
) -> None:
    await ask(client, world.repo_id, "verify_password")
    messages = world.completer.calls[0]["messages"]
    assert [m["role"] for m in messages] == ["system", "user"]
    # The seeded chunk says lines 1-1 but holds two lines; the prompt follows the text.
    assert "### app/module.py:L1-L2" in messages[1]["content"]
    assert "1 | def verify_password(password, hashed):" in messages[1]["content"]
    assert "Question: verify_password" in messages[1]["content"]
    assert world.embedder.queries == ["verify_password"]  # The question is embedded as a query


# ---- sessions --------------------


async def test_without_a_session_id_each_question_starts_a_new_conversation(
    client: AsyncClient, world: World
) -> None:
    first = events((await ask(client, world.repo_id)).text)[-1][1]["session_id"]
    second = events((await ask(client, world.repo_id)).text)[-1][1]["session_id"]
    assert first != second
    assert await count(world.factory, ChatSession, ChatSession.repo_id == world.repo_id) == 2


async def test_a_session_id_continues_the_conversation_with_its_history(
    client: AsyncClient, world: World
) -> None:
    first = events((await ask(client, world.repo_id, "first question")).text)[-1][1]
    again = await ask(client, world.repo_id, "second question", session_id=first["session_id"])
    assert events(again.text)[-1][1]["session_id"] == first["session_id"]
    assert await count(world.factory, ChatSession, ChatSession.repo_id == world.repo_id) == 1
    assert (
        await count(world.factory, ChatMessage, ChatMessage.session_id == first["session_id"]) == 4
    )

    messages = world.completer.calls[1]["messages"]  # The second request
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
    assert messages[1]["content"] == "first question" and messages[2]["content"] == CLEANED
    assert "Question: second question" in messages[3]["content"]


# ---- access --------------------


async def test_a_repo_that_is_not_in_the_callers_list_is_404(
    client: AsyncClient, world: World
) -> None:
    response = await ask(client, world.other_repo_id)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
    assert world.completer.calls == []  # No model call was made


async def test_a_missing_repo_is_the_same_404(client: AsyncClient, world: World) -> None:
    assert (await ask(client, 999_999_999)).status_code == 404


async def test_someone_elses_conversation_is_404_even_with_a_valid_id(
    client: AsyncClient, world: World
) -> None:
    mine = events((await ask(client, world.repo_id)).text)[-1][1]["session_id"]
    response = await client.post(
        f"/api/v1/repos/{world.other_repo_id}/chat",
        json={"message": "hi", "session_id": mine},
        headers=OTHER,
    )
    assert response.status_code == 404  # Not allowed to read it, and it is another repo's too
    stolen = await client.post(
        f"/api/v1/repos/{world.repo_id}/chat",
        json={"message": "hi", "session_id": mine},
        headers=OTHER,
    )
    assert stolen.status_code == 404


async def test_a_session_of_another_repo_is_404(client: AsyncClient, world: World) -> None:
    async with world.factory() as session:
        session.add(UserRepo(user_id=world.me, repo_id=world.other_repo_id))
        await session.commit()
    elsewhere = events((await ask(client, world.other_repo_id)).text)[-1][1]["session_id"]
    response = await ask(client, world.repo_id, session_id=elsewhere)
    assert response.status_code == 404


async def test_a_repo_still_being_indexed_is_409(client: AsyncClient, world: World) -> None:
    response = await ask(client, world.pending_repo_id)
    assert response.status_code == 409 and response.json()["error"]["code"] == "repo_not_ready"


async def test_it_needs_a_token_and_a_message(client: AsyncClient, world: World) -> None:
    url = f"/api/v1/repos/{world.repo_id}/chat"
    assert (await client.post(url, json={"message": "hi"})).status_code == 401
    for body in ({}, {"message": ""}, {"message": "   "}, {"message": "x" * 4001}):
        response = await client.post(url, json=body, headers=ME)
        assert response.status_code == 422, body
        assert response.json()["error"]["code"] == "validation_error"
    assert world.completer.calls == []


# ---- rate limit --------------------


async def test_the_rate_limit_returns_429_with_retry_after(
    client: AsyncClient, world: World, redis_client: Redis
) -> None:
    await redis_client.set(f"rl:chat:{world.me}", get_settings().chat_rate_limit, ex=60)
    response = await ask(client, world.repo_id)
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "rate_limited"
    assert 1 <= int(response.headers["retry-after"]) <= 60
    assert world.completer.calls == []
    assert await count(world.factory, ChatSession, ChatSession.repo_id == world.repo_id) == 0


# ---- providers --------------------


async def test_a_429_from_the_first_model_falls_back_in_the_same_request(
    client: AsyncClient, world: World
) -> None:
    world.completer.behaviours[PRIMARY] = rate_limit_error(PRIMARY)
    got = events((await ask(client, world.repo_id)).text)
    assert [n for n, _ in got][-2:] == ["citations", "done"]
    assert got[-1][1]["model"] == FALLBACK
    assert world.completer.models_called == [PRIMARY, FALLBACK]
    assert got[-2][1]["citations"] == [{"path": "app/module.py", "start_line": 2, "end_line": 2}]


async def test_when_every_model_fails_the_stream_ends_with_an_error_event(
    client: AsyncClient, world: World
) -> None:
    world.completer.behaviours[PRIMARY] = unavailable_error(PRIMARY)
    world.completer.behaviours[FALLBACK] = unavailable_error(FALLBACK)
    response = await ask(client, world.repo_id)
    assert response.status_code == 200  # The headers were already sent as the stream began
    assert events(response.text) == [
        (
            "error",
            {"code": "llm_unavailable", "message": "The AI assistant is not available right now."},
        )
    ]
    # The question stays, no half answer is saved, and the provider's text never leaks.
    assert await count(world.factory, ChatMessage, ChatMessage.role == "user") == 1
    assert await count(world.factory, ChatMessage, ChatMessage.role == "assistant") == 0
    assert "overloaded" not in response.text


async def test_both_models_rate_limited_is_a_coded_error_with_a_wait(
    client: AsyncClient, world: World
) -> None:
    world.completer.behaviours[PRIMARY] = rate_limit_error(PRIMARY)
    world.completer.behaviours[FALLBACK] = rate_limit_error(FALLBACK)
    ((name, data),) = events((await ask(client, world.repo_id)).text)
    assert name == "error" and data["code"] == "llm_rate_limited"
    assert "AIza" not in data["message"]


async def test_a_model_that_breaks_mid_answer_ends_in_an_error_not_a_hang(
    client: AsyncClient, world: World
) -> None:
    world.completer.behaviours[PRIMARY] = ([chunk("Partial ")], bad_request_error(PRIMARY))
    got = events((await ask(client, world.repo_id)).text)
    assert [n for n, _ in got] == ["token", "error"]
    assert await count(world.factory, ChatMessage, ChatMessage.role == "assistant") == 0


async def test_an_empty_answer_is_an_error(client: AsyncClient, world: World) -> None:
    world.completer.behaviours[PRIMARY] = ([chunk(None, usage=(5, 0))], None)
    got = events((await ask(client, world.repo_id)).text)
    assert got[-1][0] == "error" and got[-1][1]["code"] == "llm_unavailable"


async def test_when_the_embedding_quota_is_out_the_question_is_still_answered(
    client: AsyncClient, world: World
) -> None:
    async def out_of_quota(text: str) -> list[float]:
        raise ThrottleError("gemini-embed", 30.0)

    world.embedder.embed_query = out_of_quota  # type: ignore[method-assign]
    got = events((await ask(client, world.repo_id, "verify_password")).text)
    assert [n for n, _ in got][-1] == "done"
    assert "### app/module.py:L1-L2" in world.completer.calls[0]["messages"][1]["content"]


# ---- disconnect and heartbeats --------------------


async def start_for(world: World, message: str = "verify_password") -> Any:
    async with world.factory() as session:
        user = await session.get(User, world.me)
        assert user is not None
        return await chat_service.start_chat(session, user, world.repo_id, None, message)


def run_stream(world: World, start: Any, **kw: Any) -> AsyncIterator[str]:
    llm = LLMClient(
        settings=get_settings().model_copy(update={"llm_model": PRIMARY, "llm_fallback": ""}),
        completer=world.completer,
    )
    return chat_service.stream_chat(
        start, maker=world.factory, llm=llm, embedder=world.embedder, settings=get_settings(), **kw
    )


async def test_closing_the_stream_cancels_the_model_request_and_saves_no_answer(
    world: World,
) -> None:
    world.completer.behaviours[PRIMARY] = stream_of("word " * 400, size=5)
    start = await start_for(world)
    stream = run_stream(world, start)
    first = await anext(stream)
    assert first.startswith("event: token")
    await stream.aclose()  # What the server does when the client goes away
    assert world.completer.streams[0].closed
    assert await count(world.factory, ChatMessage, ChatMessage.role == "assistant") == 0


async def test_cancelling_the_stream_task_also_closes_the_model_stream(world: World) -> None:
    gate = asyncio.Event()

    class Hanging:
        closed = False

        def __aiter__(self) -> "Hanging":
            return self

        async def __anext__(self) -> Any:
            await gate.wait()  # Never set: the model is "thinking" forever
            raise StopAsyncIteration

        async def aclose(self) -> None:
            Hanging.closed = True

    async def completer(**kwargs: Any) -> Hanging:
        return Hanging()

    world.completer = completer  # type: ignore[assignment]
    start = await start_for(world)

    async def consume() -> None:
        async for _ in run_stream(world, start, heartbeat_seconds=0.05):
            pass

    task = asyncio.create_task(consume())
    await asyncio.sleep(0.3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert Hanging.closed


async def test_a_slow_start_is_covered_by_heartbeats(world: World) -> None:
    async def slow(text: str) -> list[float]:
        await asyncio.sleep(0.25)
        return await FakeEmbeddingProvider().embed_query(text)

    world.embedder.embed_query = slow  # type: ignore[method-assign]
    start = await start_for(world)
    chunks = [part async for part in run_stream(world, start, heartbeat_seconds=0.05)]
    beats = [i for i, part in enumerate(chunks) if part == ": heartbeat\n\n"]
    first_token = next(i for i, part in enumerate(chunks) if part.startswith("event: token"))
    assert len(beats) >= 2 and max(beats) < first_token
    assert chunks[-1].startswith("event: done")


async def test_the_dropped_citation_count_is_logged_once_per_answer(
    client: AsyncClient, world: World, caplog: pytest.LogCaptureFixture
) -> None:
    import logging

    with caplog.at_level(logging.INFO, logger="app.chat"):
        await ask(client, world.repo_id)
    lines = [r for r in caplog.records if r.getMessage() == "citations checked"]
    assert len(lines) == 1
    record = lines[0]
    assert (record.found, record.valid, record.dropped) == (3, 1, 2)  # type: ignore[attr-defined]
    assert record.repo_id == world.repo_id  # type: ignore[attr-defined]


# ---- saved conversations --------------------


async def ask_as_other(client: AsyncClient, repo_id: int, message: str) -> int:
    response = await client.post(
        f"/api/v1/repos/{repo_id}/chat", json={"message": message}, headers=OTHER
    )
    return int(events(response.text)[-1][1]["session_id"])


async def test_sessions_are_listed_newest_activity_first_titled_by_the_first_question(
    client: AsyncClient, world: World
) -> None:
    first = events((await ask(client, world.repo_id, "First question about passwords")).text)
    second = events((await ask(client, world.repo_id, "Second question")).text)
    first_id, second_id = first[-1][1]["session_id"], second[-1][1]["session_id"]

    listed = await client.get(f"/api/v1/repos/{world.repo_id}/chat/sessions", headers=ME)
    assert listed.status_code == 200
    body = listed.json()
    assert body["total"] == 2
    assert [(s["id"], s["title"]) for s in body["items"]] == [
        (second_id, "Second question"),
        (first_id, "First question about passwords"),
    ]

    # Continuing the older conversation moves it to the top.
    await ask(client, world.repo_id, "Follow-up", session_id=first_id)
    again = await client.get(f"/api/v1/repos/{world.repo_id}/chat/sessions", headers=ME)
    assert [s["id"] for s in again.json()["items"]] == [first_id, second_id]
    top = again.json()["items"][0]
    assert top["last_message_at"] >= top["created_at"]


async def test_a_long_first_question_gives_a_shortened_title(
    client: AsyncClient, world: World
) -> None:
    await ask(client, world.repo_id, "word " * 100)
    listed = await client.get(f"/api/v1/repos/{world.repo_id}/chat/sessions", headers=ME)
    assert len(listed.json()["items"][0]["title"]) == 80


async def test_the_list_never_includes_another_users_or_another_repos_conversations(
    client: AsyncClient, world: World
) -> None:
    await ask_as_other(client, world.other_repo_id, "theirs")
    await ask(client, world.repo_id, "mine")
    listed = await client.get(f"/api/v1/repos/{world.repo_id}/chat/sessions", headers=ME)
    assert [s["title"] for s in listed.json()["items"]] == ["mine"]


async def test_listing_sessions_of_a_repo_you_did_not_import_is_404(
    client: AsyncClient, world: World
) -> None:
    response = await client.get(f"/api/v1/repos/{world.other_repo_id}/chat/sessions", headers=ME)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


async def test_chat_history_needs_a_token(client: AsyncClient, world: World) -> None:
    listed = await client.get(f"/api/v1/repos/{world.repo_id}/chat/sessions")
    messages = await client.get(f"/api/v1/repos/{world.repo_id}/chat/sessions/1/messages")
    assert (listed.status_code, messages.status_code) == (401, 401)


async def test_messages_come_back_oldest_first_with_validated_citations(
    client: AsyncClient, world: World
) -> None:
    done = events((await ask(client, world.repo_id, "How is the password checked?")).text)[-1][1]
    await ask(client, world.repo_id, "And resets?", session_id=done["session_id"])

    response = await client.get(
        f"/api/v1/repos/{world.repo_id}/chat/sessions/{done['session_id']}/messages", headers=ME
    )
    assert response.status_code == 200
    body = response.json()
    assert body["session"]["id"] == done["session_id"]
    assert body["session"]["title"] == "How is the password checked?"
    messages = body["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant"]
    assert messages[0]["content"] == "How is the password checked?"
    assert messages[0]["citations"] == []
    assert messages[1]["content"] == CLEANED
    assert messages[1]["citations"] == [{"path": "app/module.py", "start_line": 1, "end_line": 1}]
    assert [m["id"] for m in messages] == sorted(m["id"] for m in messages)


async def test_another_users_conversation_is_404(client: AsyncClient, world: World) -> None:
    mine = events((await ask(client, world.repo_id)).text)[-1][1]["session_id"]
    response = await client.get(
        f"/api/v1/repos/{world.repo_id}/chat/sessions/{mine}/messages", headers=OTHER
    )
    assert response.status_code == 404  # OTHER has not imported this repo either


async def test_a_conversation_read_through_another_repo_or_unknown_id_is_404(
    client: AsyncClient, world: World
) -> None:
    mine = events((await ask(client, world.repo_id)).text)[-1][1]["session_id"]
    async with world.factory() as session:
        session.add(UserRepo(user_id=world.other, repo_id=world.repo_id))
        session.add(UserRepo(user_id=world.me, repo_id=world.other_repo_id))
        await session.commit()

    # The other user now has the repo linked, but the conversation is still not theirs.
    theirs = await client.get(
        f"/api/v1/repos/{world.repo_id}/chat/sessions/{mine}/messages", headers=OTHER
    )
    # Mine, asked through a different repo of mine.
    wrong_repo = await client.get(
        f"/api/v1/repos/{world.other_repo_id}/chat/sessions/{mine}/messages", headers=ME
    )
    unknown = await client.get(
        f"/api/v1/repos/{world.repo_id}/chat/sessions/999999999/messages", headers=ME
    )
    assert [r.status_code for r in (theirs, wrong_repo, unknown)] == [404, 404, 404]
