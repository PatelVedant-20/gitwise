"""The whole RAG path on one real index: files -> chunks -> embeddings -> search -> answer.

The sample repository is indexed the way ingestion does it, embedded with the fake provider,
then asked about through the real endpoints with a fake model. Nothing reaches a provider.

The fake embedder maps a text to an unrelated vector, so only full-text search is meaningful
here; vector search is covered with exact-match vectors in test_vector_search.py.
"""

import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import get_embedder, get_llm, get_session_maker
from app.core.config import get_settings
from app.db.session import get_db
from app.models import AiNote, CodeChunk, Repository, RepoStatus, RepoSummary, User, UserRepo
from app.schemas.architecture import Architecture
from app.services.architecture import generate_architecture
from app.services.embedding_stage import coverage, embed_pending
from app.services.llm import LLMClient
from app.services.prompts import RepoRef, chunk_header
from app.services.summary import generate_summary
from tests.fake_embeddings import FakeEmbeddingProvider
from tests.fake_llm import FakeCompleter, RepoCompleter, chunk, response
from tests.indexing import index_directory
from tests.integration.test_chat_api import events
from tests.sample_repo import build_sample_repo
from tests.tokens import auth_headers

Factory = async_sessionmaker[AsyncSession]
PRIMARY = "gemini/fake-pro"
ME = auth_headers(github_id=711, login="rag-me")
REF = RepoRef("o", "shop", "d" * 40)


@dataclass
class Indexed:
    repo_id: int
    factory: Factory
    embedder: FakeEmbeddingProvider
    discount_chunk: tuple[str, int, int]  # path, start line, end line


@pytest.fixture
async def indexed(
    app: FastAPI,
    session_factory: Factory,
    tmp_path: Path,
    fake_embedding_provider: FakeEmbeddingProvider,
) -> AsyncIterator[Indexed]:
    async def real_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = real_db
    app.dependency_overrides[get_session_maker] = lambda: session_factory
    app.dependency_overrides[get_embedder] = lambda: fake_embedding_provider

    async with session_factory() as session:
        user = User(github_id=711, login="rag-me")
        session.add(user)
        await session.flush()
        repo = Repository(
            owner="o",
            name="shop",
            default_branch="main",
            commit_sha="d" * 40,
            status=RepoStatus.READY,
        )
        session.add(repo)
        await session.flush()
        session.add(UserRepo(user_id=user.id, repo_id=repo.id))
        await index_directory(session, repo.id, build_sample_repo(tmp_path / "repo"))
        await session.commit()
        repo_id, user_id = repo.id, user.id

    async with session_factory() as session:
        await embed_pending(session, repo_id, fake_embedding_provider, batch_size=7)
        found = (
            await session.execute(
                select(CodeChunk.path, CodeChunk.start_line, CodeChunk.end_line)
                .where(
                    CodeChunk.repo_id == repo_id,
                    CodeChunk.path == "app/service.py",
                    CodeChunk.content.ilike("%discount%"),
                )
                .order_by(CodeChunk.start_line)
                .limit(1)
            )
        ).one()

    yield Indexed(repo_id, session_factory, fake_embedding_provider, tuple(found))  # type: ignore[arg-type]

    async with session_factory() as session:
        await session.execute(delete(Repository).where(Repository.id == repo_id))
        await session.execute(delete(User).where(User.id == user_id))
        await session.commit()


def stream_of(text: str) -> tuple[list[Any], None]:
    pieces = [text[i : i + 20] for i in range(0, len(text), 20)]
    return [chunk(p) for p in pieces] + [chunk(None, usage=(200, 40))], None


# ---- the index -----------------------------------------------------------------


async def test_every_chunk_of_the_indexed_repo_is_embedded_once(indexed: Indexed) -> None:
    async with indexed.factory() as session:
        state = await coverage(session, indexed.repo_id)
    assert state.total > 10
    assert state.embedded == state.total
    assert sum(indexed.embedder.batches) == state.total  # Nothing embedded twice
    assert max(indexed.embedder.batches) <= 7


# ---- asking -----------------------------------------------------------------


async def test_a_question_finds_the_right_code_and_only_real_ranges_are_cited(
    app: FastAPI,
    client: AsyncClient,
    indexed: Indexed,
    fake_llm: Callable[..., tuple[LLMClient, FakeCompleter]],
) -> None:
    path, start, end = indexed.discount_chunk
    answer = (
        f"The discount depends on the order total [{path}:L{start}-L{end}]. "
        "It is also used by a made-up module [web/nope.ts:L1-L9] "
        f"and a line the model never saw [{path}:L9000-L9001]."
    )
    llm, completer = fake_llm({PRIMARY: stream_of(answer)})
    app.dependency_overrides[get_llm] = lambda: llm

    reply = await client.post(
        f"/api/v1/repos/{indexed.repo_id}/chat",
        json={"message": "How is the discount calculated?"},
        headers=ME,
    )

    assert reply.status_code == 200
    got = events(reply.text)
    assert [name for name, _ in got][-2:] == ["citations", "done"]
    # The model was shown the discount code, under the header its citation must match.
    prompt = completer.calls[0]["messages"][-1]["content"]
    assert chunk_header(path, start, end) in prompt
    assert indexed.embedder.queries == ["How is the discount calculated?"]
    # Only the range it was shown survives; the invented file and the far-away lines do not.
    assert got[-2][1] == {"citations": [{"path": path, "start_line": start, "end_line": end}]}
    assert "nope.ts" not in got[-1][1]["content"]
    assert f"[{path}:L{start}-L{end}]" in got[-1][1]["content"]


async def test_a_second_question_in_the_same_conversation_carries_the_history(
    app: FastAPI,
    client: AsyncClient,
    indexed: Indexed,
    fake_llm: Callable[..., tuple[LLMClient, FakeCompleter]],
) -> None:
    llm, completer = fake_llm({PRIMARY: stream_of("Plain answer without a citation.")})
    app.dependency_overrides[get_llm] = lambda: llm
    url = f"/api/v1/repos/{indexed.repo_id}/chat"

    first = events(
        (await client.post(url, json={"message": "What does format do?"}, headers=ME)).text
    )
    session_id = first[-1][1]["session_id"]
    await client.post(url, json={"session_id": session_id, "message": "And refunds?"}, headers=ME)

    second_prompt = json.dumps(completer.calls[1]["messages"])
    assert "What does format do?" in second_prompt
    assert "Plain answer without a citation." in second_prompt


# ---- the overview -----------------------------------------------------------------


async def test_the_overview_the_architecture_and_the_notes_come_from_the_same_index(
    client: AsyncClient, indexed: Indexed
) -> None:
    settings = get_settings().model_copy(update={"llm_model": PRIMARY, "llm_fallback": ""})
    completer = RepoCompleter("A small shop with a Python service and a web client.")
    llm = LLMClient(settings=settings, completer=completer)

    async with indexed.factory() as session:
        assert await generate_summary(session, indexed.repo_id, REF, llm, settings) is True
        stored = await generate_architecture(session, indexed.repo_id, REF, llm)
    assert stored.source == "model"

    headers = {"headers": ME}
    summary = (await client.get(f"/api/v1/repos/{indexed.repo_id}/summary", **headers)).json()
    assert summary["status"] == "ready"
    assert summary["overview"] == "A small shop with a Python service and a web client."
    assert "python" in {lang["name"] for lang in summary["stack"]["languages"]}

    architecture = (
        await client.get(f"/api/v1/repos/{indexed.repo_id}/architecture", **headers)
    ).json()
    assert architecture["source"] == "model"
    assert Architecture.model_validate(
        {k: v for k, v in architecture.items() if k not in {"repo_id", "generated_at"}}
    ).groups


async def test_a_file_explanation_is_written_once_for_the_indexed_repo(
    app: FastAPI,
    client: AsyncClient,
    indexed: Indexed,
    fake_llm: Callable[..., tuple[LLMClient, FakeCompleter]],
) -> None:
    llm, completer = fake_llm(
        {PRIMARY: response("It works out order totals and the discounts that apply to them.")}
    )
    app.dependency_overrides[get_llm] = lambda: llm
    url = f"/api/v1/repos/{indexed.repo_id}/explain"

    one = await client.post(url, json={"path": "app/service.py"}, headers=ME)
    two = await client.post(url, json={"path": "app/service.py"}, headers=ME)

    assert (one.json()["cached"], two.json()["cached"]) == (False, True)
    assert len(completer.calls) == 1
    async with indexed.factory() as session:
        stored = await session.scalar(
            select(func.count()).select_from(AiNote).where(AiNote.repo_id == indexed.repo_id)
        )
        overview = await session.scalar(
            select(func.count())
            .select_from(RepoSummary)
            .where(RepoSummary.repo_id == indexed.repo_id)
        )
    assert stored == 1 and overview == 0  # Explaining does not write the overview
