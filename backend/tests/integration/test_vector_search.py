"""vector_search on real pgvector, including the filtered-HNSW problem it exists to avoid."""

import logging

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.seed import fake_embedding
from app.models import CodeChunk
from app.services import retrieval
from app.services.retrieval import vector_search
from tests.chunks import SeededRepo, seed_repo

SMALL = 40
BIG = 600


@pytest.fixture
async def crowded(db_session: AsyncSession) -> tuple[SeededRepo, SeededRepo, SeededRepo]:
    """A small repository sitting in an index shared with two big ones.

    On a table this small the planner would ignore the HNSW index and answer exactly from the
    repo_id index, hiding the problem. In a big table it chooses HNSW, so that situation is
    recreated here: the repo_id index is dropped (DDL is transactional, so the test's
    rollback brings it back) and sequential scans are made unattractive.
    """
    await db_session.execute(text("DROP INDEX ix_code_chunks_repo_id"))
    # The reuse index (embedding_model, content_hash) is also a partial index over embedded
    # rows. It is no use for this query, but with the other routes removed the planner would
    # walk it instead of HNSW, so it goes too.
    await db_session.execute(text("DROP INDEX ix_code_chunks_reuse"))
    await db_session.execute(
        text(
            "SELECT set_config('enable_seqscan', 'off', true),"
            " set_config('enable_bitmapscan', 'off', true)"
        )
    )
    big_a = await seed_repo(db_session, "big-a", [f"alpha {i}" for i in range(BIG)])
    big_b = await seed_repo(db_session, "big-b", [f"beta {i}" for i in range(BIG)])
    small = await seed_repo(db_session, "small", [f"small {i}" for i in range(SMALL)])
    return big_a, big_b, small


async def exact_top(session: AsyncSession, repo_id: int, query: list[float], n: int) -> list[int]:
    """The true nearest chunks. `+ 0` keeps the HNSW index out of the plan."""
    distance = CodeChunk.embedding.cosine_distance(query) + 0
    ids = await session.scalars(
        select(CodeChunk.id)
        .where(CodeChunk.repo_id == repo_id, CodeChunk.embedding.is_not(None))
        .order_by(distance)
        .limit(n)
    )
    return list(ids)


async def test_a_plain_filtered_index_query_really_does_come_up_short(
    db_session: AsyncSession, crowded: tuple[SeededRepo, SeededRepo, SeededRepo]
) -> None:
    """The control: without iterative scan the problem is real, so the next test means something."""
    _, _, small = crowded
    await db_session.execute(
        text(
            "SELECT set_config('hnsw.iterative_scan', 'off', true),"
            " set_config('hnsw.ef_search', '40', true)"
        )
    )
    query = fake_embedding("an unrelated question")
    distance = CodeChunk.embedding.cosine_distance(query)
    rows = (
        await db_session.scalars(
            select(CodeChunk.id)
            .where(CodeChunk.repo_id == small.repo_id)
            .order_by(distance)
            .limit(30)
        )
    ).all()
    assert len(rows) < 30


async def test_a_small_repo_in_a_crowded_index_still_gets_its_full_page(
    db_session: AsyncSession, crowded: tuple[SeededRepo, SeededRepo, SeededRepo]
) -> None:
    _, _, small = crowded
    query = fake_embedding("an unrelated question")
    hits = await vector_search(db_session, small.repo_id, query, limit=30)
    assert len(hits) == 30
    assert {h.chunk_id for h in hits} <= set(small.chunk_ids)  # Nothing from the big repos
    distances = [h.distance for h in hits]
    assert distances == sorted(distances)

    truth = set(await exact_top(db_session, small.repo_id, query, 30))
    recall = len({h.chunk_id for h in hits} & truth) / 30
    assert recall >= 0.8, recall  # The index is approximate, but not carelessly so


async def test_asking_for_more_than_exists_returns_everything_there_is(
    db_session: AsyncSession, crowded: tuple[SeededRepo, SeededRepo, SeededRepo]
) -> None:
    _, _, small = crowded
    hits = await vector_search(db_session, small.repo_id, fake_embedding("q"), limit=100)
    assert sorted(h.chunk_id for h in hits) == sorted(small.chunk_ids)


async def test_the_big_repos_are_served_too_and_never_mixed(
    db_session: AsyncSession, crowded: tuple[SeededRepo, SeededRepo, SeededRepo]
) -> None:
    big_a, big_b, small = crowded
    for repo in (big_a, big_b):
        hits = await vector_search(db_session, repo.repo_id, fake_embedding("q"), limit=30)
        assert len(hits) == 30 and {h.chunk_id for h in hits} <= set(repo.chunk_ids)
    assert not {h.chunk_id for h in hits} & set(small.chunk_ids)


async def test_the_exact_fallback_fills_the_page_when_the_index_gives_up(
    db_session: AsyncSession,
    crowded: tuple[SeededRepo, SeededRepo, SeededRepo],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _, _, small = crowded
    monkeypatch.setattr(retrieval, "MAX_SCAN_TUPLES", 50)  # The index stops almost at once
    monkeypatch.setattr(retrieval, "ITERATIVE_SCAN", "off")  # ...and does not continue
    query = fake_embedding("another question")
    with caplog.at_level(logging.INFO, logger="app.retrieval"):
        hits = await vector_search(db_session, small.repo_id, query, limit=30)
    assert "fell back to an exact scan" in caplog.text
    assert len(hits) == 30
    # The fallback is exact, so it matches the true nearest chunks.
    assert [h.chunk_id for h in hits] == await exact_top(db_session, small.repo_id, query, 30)


async def test_the_nearest_chunk_is_first_and_hits_carry_what_citations_need(
    db_session: AsyncSession,
) -> None:
    repo = await seed_repo(
        db_session, "r", ["def login(): ...", "def logout(): ...", "def hash(): ..."], path="a/b.py"
    )
    hits = await vector_search(db_session, repo.repo_id, fake_embedding("def logout(): ..."), 3)
    first = hits[0]
    assert first.content == "def logout(): ..." and first.distance == pytest.approx(0, abs=1e-6)
    assert (first.path, first.start_line, first.end_line, first.symbol) == (
        "a/b.py",
        2,
        2,
        "symbol_1",
    )
    assert first.chunk_id == repo.chunk_ids[1]
    assert hits[1].distance > first.distance


async def test_chunks_without_a_vector_are_skipped(db_session: AsyncSession) -> None:
    repo = await seed_repo(
        db_session, "r", ["one", "two", "three", "four"], embed=[True, False, True, False]
    )
    hits = await vector_search(db_session, repo.repo_id, fake_embedding("one"), limit=30)
    assert sorted(h.content for h in hits) == ["one", "three"]


async def test_a_repo_with_no_vectors_gives_nothing_and_a_missing_repo_too(
    db_session: AsyncSession,
) -> None:
    repo = await seed_repo(db_session, "r", ["x", "y"], embed=False)
    assert await vector_search(db_session, repo.repo_id, fake_embedding("x")) == []
    assert await vector_search(db_session, 999_999_999, fake_embedding("x")) == []


async def test_bad_arguments(db_session: AsyncSession) -> None:
    repo = await seed_repo(db_session, "r", ["x"])
    with pytest.raises(ValueError):
        await vector_search(db_session, repo.repo_id, [0.1] * 767)
    assert await vector_search(db_session, repo.repo_id, fake_embedding("x"), limit=0) == []


async def test_the_index_settings_are_local_to_the_transaction(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        read = text("SELECT current_setting('hnsw.iterative_scan', true)")
        await vector_search(session, 999_999_999, fake_embedding("x"))
        during = (await session.execute(read)).scalar_one()
        await session.commit()
        after = (await session.execute(read)).scalar_one()
    assert during == "relaxed_order"
    assert after != "relaxed_order"  # SET LOCAL ended with the transaction
