"""full_text_search on the generated tsv column, against real Postgres."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.retrieval import full_text_search
from tests.chunks import seed_repo

CODE = [
    "def get_user_name(user_id):\n    return db.users[user_id].name",
    "def hash_password(password):\n    return bcrypt.hash(password)",
    "def verify_password(password, hashed):\n    return bcrypt.check(password, hashed)",
    "class PasswordResetEmail:\n    template = 'password reset'",
    "def unrelated():\n    return 42",
]


async def contents(session: AsyncSession, repo_id: int, query: str, limit: int = 30) -> list[str]:
    return [h.content for h in await full_text_search(session, repo_id, query, limit)]


async def test_an_identifier_finds_the_code_that_defines_it(db_session: AsyncSession) -> None:
    repo = await seed_repo(db_session, "r", CODE)
    assert await contents(db_session, repo.repo_id, "get_user_name") == [CODE[0]]
    # Matching ignores case.
    assert await contents(db_session, repo.repo_id, "BCRYPT.HASH") == [CODE[1]]


async def test_the_parts_of_a_dotted_call_are_searchable(db_session: AsyncSession) -> None:
    """`bcrypt.hash(` used to be indexed as one host-name token, so `bcrypt` and `hash` alone
    found nothing. The whole dotted name and each part must now work."""
    repo = await seed_repo(db_session, "r", CODE)
    assert await contents(db_session, repo.repo_id, "bcrypt.hash") == [CODE[1]]
    assert await contents(db_session, repo.repo_id, "bcrypt") == [CODE[1], CODE[2]]
    assert CODE[1] in await contents(db_session, repo.repo_id, "hash")
    assert await contents(db_session, repo.repo_id, "check") == [CODE[2]]


async def test_the_parts_of_a_file_path_are_searchable(db_session: AsyncSession) -> None:
    repo = await seed_repo(
        db_session, "r", ["def run(): ..."], path="src/services/payment-gateway/client.py"
    )
    for word in ("services", "payment", "gateway", "client", "py"):
        assert len(await contents(db_session, repo.repo_id, word)) == 1, word
    assert await contents(db_session, repo.repo_id, "src/services/payment-gateway/client.py")


async def test_other_separators_split_too(db_session: AsyncSession) -> None:
    code = ["url = config.API_HOST:8080\nlog.info('see std::vector and a.b.c.d')"]
    repo = await seed_repo(db_session, "r", code)
    for word in ("config", "API_HOST", "vector", "std", "info", "log"):
        assert await contents(db_session, repo.repo_id, word) == code, word


async def test_a_word_that_is_not_there_still_matches_nothing(db_session: AsyncSession) -> None:
    repo = await seed_repo(db_session, "r", CODE)
    assert await contents(db_session, repo.repo_id, "argon2") == []
    assert await contents(db_session, repo.repo_id, "bcryp") == []  # No prefix matching


async def test_a_camel_case_question_finds_snake_case_code(db_session: AsyncSession) -> None:
    repo = await seed_repo(db_session, "r", CODE)
    assert await contents(db_session, repo.repo_id, "getUserName") == [CODE[0]]
    assert await contents(db_session, repo.repo_id, "hashPassword") == [CODE[1]]


async def test_a_natural_language_question_matches_on_any_content_word(
    db_session: AsyncSession,
) -> None:
    repo = await seed_repo(db_session, "r", CODE)
    found = await contents(db_session, repo.repo_id, "Where is the password hashed?")
    assert set(found) == {CODE[1], CODE[2], CODE[3]}  # "password" is in all three
    assert CODE[2] == found[0]  # "hashed" is only in verify_password, on top of "password"


async def test_more_matching_terms_rank_higher(db_session: AsyncSession) -> None:
    repo = await seed_repo(db_session, "r", CODE)
    hits = await full_text_search(db_session, repo.repo_id, "verify password hashed check")
    assert hits[0].content == CODE[2]  # Has all four
    ranks = [h.text_rank for h in hits]
    assert ranks == sorted(ranks, reverse=True) and all(r and r > 0 for r in ranks)


async def test_the_file_path_and_symbol_are_searchable(db_session: AsyncSession) -> None:
    repo = await seed_repo(db_session, "r", ["x = 1", "y = 2"], path="app/auth/login.py")
    assert len(await contents(db_session, repo.repo_id, "app/auth/login.py")) == 2
    # symbol_1 is "symbol" and "1": both chunks have "symbol", only the second is symbol_1.
    assert await contents(db_session, repo.repo_id, "symbol_1") == ["y = 2", "x = 1"]


async def test_only_the_requested_repo_is_searched(db_session: AsyncSession) -> None:
    mine = await seed_repo(db_session, "mine", ["def shared_name(): ..."])
    await seed_repo(db_session, "theirs", ["def shared_name(): ...", "def shared_name2(): ..."])
    hits = await full_text_search(db_session, mine.repo_id, "shared_name")
    assert [h.chunk_id for h in hits] == mine.chunk_ids


async def test_chunks_without_an_embedding_are_still_found(db_session: AsyncSession) -> None:
    repo = await seed_repo(db_session, "r", ["def findme(): ..."], embed=False)
    assert await contents(db_session, repo.repo_id, "findme") == ["def findme(): ..."]


async def test_the_limit_is_respected_and_ties_are_stable(db_session: AsyncSession) -> None:
    repo = await seed_repo(db_session, "r", [f"common word {i}" for i in range(50)])
    first = await full_text_search(db_session, repo.repo_id, "common", limit=30)
    again = await full_text_search(db_session, repo.repo_id, "common", limit=30)
    assert len(first) == 30 and [h.chunk_id for h in first] == [h.chunk_id for h in again]
    assert await full_text_search(db_session, repo.repo_id, "common", limit=0) == []


@pytest.mark.parametrize("query", ["", "   ", "!!! ???", "&|!():*<->", "\x00", "the of a", "..."])
async def test_empty_and_punctuation_only_queries_match_nothing(
    db_session: AsyncSession, query: str
) -> None:
    repo = await seed_repo(db_session, "r", CODE)
    assert await full_text_search(db_session, repo.repo_id, query) == []


@pytest.mark.parametrize(
    "query",
    [
        "foo & bar | !baz",
        "(unbalanced",
        "'quote",
        'say "hi" there',
        "a <-> b <2> c",
        "pass:* word:A",
        "'; DROP TABLE code_chunks; --",
        "back\\slash",
        "x" * 100_000,
        " ".join(["password"] * 5000),
    ],
)
async def test_hostile_queries_never_break_the_search_or_inject(
    db_session: AsyncSession, query: str
) -> None:
    repo = await seed_repo(db_session, "r", CODE)
    hits = await full_text_search(db_session, repo.repo_id, query)
    assert isinstance(hits, list)
    # The table is still there and still searchable afterwards.
    assert await contents(db_session, repo.repo_id, "get_user_name") == [CODE[0]]


async def test_a_phrase_query_does_not_get_interpreted_as_operators(
    db_session: AsyncSession,
) -> None:
    repo = await seed_repo(db_session, "r", CODE)
    # "!password" must not mean NOT password: it is just the word.
    assert set(await contents(db_session, repo.repo_id, "!password")) == {CODE[1], CODE[2], CODE[3]}
