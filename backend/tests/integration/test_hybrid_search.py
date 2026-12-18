"""hybrid_search: both searches at once, each on its own session, fused with RRF.

The two searches use separate connections, so the data must be committed (a rolled back test
transaction would be invisible to them). Each test deletes what it created.
"""

from collections.abc import AsyncIterator, Callable, Coroutine
from typing import Any

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.seed import fake_embedding
from app.models import Repository
from app.services.retrieval import hybrid_search
from tests.chunks import SeededRepo, seed_repo

CODE = [
    "def verify_password(password, hashed):\n    return check(password, hashed)",
    "def reset_password_email(user):\n    return render('password reset')",
    "def get_user_name(user_id):\n    return users[user_id]",
    "def unrelated_helper():\n    return 42",
    "class Config:\n    debug = False",
]

Factory = async_sessionmaker[AsyncSession]


@pytest.fixture
async def seeded(
    session_factory: Factory,
) -> AsyncIterator[Callable[..., Coroutine[Any, Any, SeededRepo]]]:
    created: list[int] = []

    async def make(name: str, contents: list[str], **kwargs: Any) -> SeededRepo:
        async with session_factory() as session:
            repo = await seed_repo(session, name, contents, **kwargs)
            await session.commit()
        created.append(repo.repo_id)
        return repo

    yield make
    async with session_factory() as session:
        await session.execute(delete(Repository).where(Repository.id.in_(created)))
        await session.commit()


async def test_a_chunk_both_searches_like_comes_first(
    session_factory: Factory, seeded: Callable[..., Coroutine[Any, Any, SeededRepo]]
) -> None:
    repo = await seeded("hybrid-a", CODE)
    hits = await hybrid_search(
        session_factory, repo.repo_id, "verify_password", fake_embedding(CODE[0])
    )
    top = hits[0]
    assert top.hit.content == CODE[0]
    assert (top.vector_rank, top.text_rank) == (1, 1)
    assert top.score == pytest.approx(2 / 61)
    assert top.hit.distance == pytest.approx(0, abs=1e-6) and top.hit.text_rank is not None
    scores = [h.score for h in hits]
    assert scores == sorted(scores, reverse=True)
    assert len({h.hit.chunk_id for h in hits}) == len(hits)  # No chunk twice


async def test_a_chunk_only_one_search_finds_still_appears(
    session_factory: Factory, seeded: Callable[..., Coroutine[Any, Any, SeededRepo]]
) -> None:
    repo = await seeded("hybrid-b", CODE)
    # The words match CODE[2]; the embedding is CODE[4]'s. Each search has its own favourite.
    hits = await hybrid_search(
        session_factory, repo.repo_id, "get_user_name", fake_embedding(CODE[4])
    )
    by_content = {h.hit.content: h for h in hits}
    assert by_content[CODE[2]].text_rank == 1 and by_content[CODE[2]].vector_rank is not None
    assert by_content[CODE[4]].vector_rank == 1 and by_content[CODE[4]].text_rank is None
    assert by_content[CODE[4]].score == pytest.approx(1 / 61)


async def test_without_an_embedding_it_falls_back_to_text_search_alone(
    session_factory: Factory, seeded: Callable[..., Coroutine[Any, Any, SeededRepo]]
) -> None:
    repo = await seeded("hybrid-c", CODE)
    hits = await hybrid_search(session_factory, repo.repo_id, "password", None)
    assert {h.hit.content for h in hits} == {CODE[0], CODE[1]}
    assert all(h.vector_rank is None and h.text_rank is not None for h in hits)


async def test_without_words_it_falls_back_to_vector_search_alone(
    session_factory: Factory, seeded: Callable[..., Coroutine[Any, Any, SeededRepo]]
) -> None:
    repo = await seeded("hybrid-d", CODE)
    hits = await hybrid_search(session_factory, repo.repo_id, "?!", fake_embedding(CODE[3]))
    assert hits[0].hit.content == CODE[3]
    assert len(hits) == len(CODE)
    assert all(h.text_rank is None and h.vector_rank is not None for h in hits)


async def test_nothing_to_search_with_gives_nothing(
    session_factory: Factory, seeded: Callable[..., Coroutine[Any, Any, SeededRepo]]
) -> None:
    repo = await seeded("hybrid-e", CODE)
    assert await hybrid_search(session_factory, repo.repo_id, "", None) == []
    assert await hybrid_search(session_factory, 999_999_999, "password", fake_embedding("x")) == []


async def test_it_returns_at_most_the_limit_and_only_this_repo(
    session_factory: Factory, seeded: Callable[..., Coroutine[Any, Any, SeededRepo]]
) -> None:
    mine = await seeded("hybrid-f", [f"shared token {i}" for i in range(80)])
    other = await seeded("hybrid-g", [f"shared token other {i}" for i in range(20)])
    hits = await hybrid_search(session_factory, mine.repo_id, "shared token", fake_embedding("q"))
    assert len(hits) == 30
    assert {h.hit.chunk_id for h in hits} <= set(mine.chunk_ids)
    assert not {h.hit.chunk_id for h in hits} & set(other.chunk_ids)
    small = await hybrid_search(
        session_factory, mine.repo_id, "shared token", fake_embedding("q"), limit=5
    )
    assert len(small) == 5


async def test_each_search_gets_its_own_session(
    session_factory: Factory, seeded: Callable[..., Coroutine[Any, Any, SeededRepo]]
) -> None:
    repo = await seeded("hybrid-h", CODE)
    opened: list[AsyncSession] = []

    class Recording:
        def __call__(self) -> Any:
            session = session_factory()
            opened.append(session)
            return session

    hits = await hybrid_search(
        Recording(),  # type: ignore[arg-type]
        repo.repo_id,
        "password",
        fake_embedding(CODE[0]),
    )
    assert hits
    assert len(opened) == 2 and opened[0] is not opened[1]  # Never one session for both
