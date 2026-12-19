"""GET /repos and GET /repos/{id} with the job, chunk count, languages and description."""

from collections.abc import Iterator
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    FileNode,
    IngestionJob,
    JobStage,
    Repository,
    RepoStatus,
    RepoSummary,
    UserRepo,
)
from app.services.repos import DESCRIPTION_CHARS, short_description
from tests.chunks import seed_repo
from tests.integration.test_api_repos_read import ME, make_repo, make_user
from tests.tokens import auth_headers

OTHER = auth_headers(github_id=602, login="other")


async def listed(client: AsyncClient) -> list[dict[str, Any]]:
    response = await client.get("/api/v1/repos", headers=ME)
    assert response.status_code == 200
    items: list[dict[str, Any]] = response.json()["items"]
    return items


async def test_each_item_carries_job_chunks_languages_and_description(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    me = await make_user(db_session, 601)
    seeded = await seed_repo(db_session, "enriched", ["a = 1", "b = 2", "c = 3"])  # python, 3 loc
    db_session.add_all(
        [
            UserRepo(user_id=me.id, repo_id=seeded.repo_id),
            FileNode(repo_id=seeded.repo_id, path="web/app.ts", language="typescript", loc=50),
            FileNode(repo_id=seeded.repo_id, path="README.md", language="markdown", loc=999),
            FileNode(repo_id=seeded.repo_id, path="package.json", language="json", loc=40),
            FileNode(repo_id=seeded.repo_id, path="main.go", language="go", loc=1),
            FileNode(repo_id=seeded.repo_id, path="A.java", language="java", loc=2),
            FileNode(repo_id=seeded.repo_id, path="notes.txt", language=None, loc=500),
            IngestionJob(repo_id=seeded.repo_id, stage=JobStage.DONE, progress=100),
            RepoSummary(
                repo_id=seeded.repo_id,
                summary="A small pricing service. It has a Python API and a web client.",
            ),
        ]
    )
    await db_session.flush()

    (item,) = await listed(client)
    assert item["id"] == seeded.repo_id
    assert item["chunk_count"] == 3
    # Largest first, prose and data formats left out, capped at three.
    assert item["languages"] == ["typescript", "python", "java"]
    assert item["description"] == "A small pricing service."
    assert item["job"]["stage"] == "done" and item["job"]["progress"] == 100
    assert item["job"]["too_large"] is False
    assert item["status"] == "ready" and item["file_count"] == 0


async def test_a_repo_with_nothing_parsed_yet_has_empty_extras(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    me = await make_user(db_session, 601)
    await make_repo(db_session, me)

    (item,) = await listed(client)
    assert item["chunk_count"] == 0
    assert item["languages"] == []
    assert item["description"] is None
    assert item["job"]["stage"] == "embedding"


async def test_a_repo_without_a_job_row_still_lists_with_a_null_job(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    me = await make_user(db_session, 601)
    repo = Repository(
        owner="o",
        name="nojob",
        default_branch="main",
        commit_sha="d" * 40,
        status=RepoStatus.QUEUED,
    )
    db_session.add(repo)
    await db_session.flush()
    db_session.add(UserRepo(user_id=me.id, repo_id=repo.id))
    await db_session.flush()

    (item,) = await listed(client)
    assert item["job"] is None


async def test_too_large_is_explicit_on_the_job_everywhere_it_appears(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    me = await make_user(db_session, 601)
    big, big_job = await make_repo(db_session, me, "big", status=RepoStatus.FAILED)
    big_job.stage, big_job.error_code = JobStage.FAILED, "repo_too_large"
    big_job.error = "The repository has more than 5000 files."
    broken, broken_job = await make_repo(db_session, me, "broken", status=RepoStatus.FAILED)
    broken_job.stage, broken_job.error_code = JobStage.FAILED, "internal_error"
    waiting, waiting_job = await make_repo(db_session, me, "waiting", status=RepoStatus.READY)
    waiting_job.error_code, waiting_job.error = "waiting_for_quota", "Waiting for quota."
    await db_session.flush()

    by_id = {item["id"]: item for item in await listed(client)}
    assert by_id[big.id]["job"]["too_large"] is True
    assert by_id[big.id]["job"]["error_code"] == "repo_too_large"
    assert by_id[broken.id]["job"]["too_large"] is False
    # A quota pause is not a failure: the stage stays "embedding".
    assert by_id[waiting.id]["job"]["stage"] == "embedding"
    assert by_id[waiting.id]["job"]["error_code"] == "waiting_for_quota"
    assert by_id[waiting.id]["job"]["too_large"] is False

    single = await client.get(f"/api/v1/jobs/{big_job.id}", headers=ME)
    assert single.json()["too_large"] is True


async def test_another_users_repos_never_appear(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    me = await make_user(db_session, 601)
    other = await make_user(db_session, 602)
    mine, _ = await make_repo(db_session, me, "mine")
    await make_repo(db_session, other, "theirs")

    assert [item["id"] for item in await listed(client)] == [mine.id]
    response = await client.get("/api/v1/repos", headers=OTHER)
    assert [item["name"] for item in response.json()["items"]] == ["theirs"]


async def test_one_repo_has_the_same_shape_as_a_list_row(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    me = await make_user(db_session, 601)
    seeded = await seed_repo(db_session, "detail", ["a = 1", "b = 2"])
    db_session.add_all(
        [
            UserRepo(user_id=me.id, repo_id=seeded.repo_id),
            IngestionJob(repo_id=seeded.repo_id, stage=JobStage.DONE, progress=100),
            RepoSummary(repo_id=seeded.repo_id, summary="A tiny service. It does little."),
        ]
    )
    await db_session.flush()

    (row,) = await listed(client)
    response = await client.get(f"/api/v1/repos/{seeded.repo_id}", headers=ME)
    assert response.status_code == 200
    assert response.json() == row
    assert response.json()["job"]["stage"] == "done"
    assert response.json()["description"] == "A tiny service."


async def test_one_repo_reports_a_running_job_a_quota_pause_and_too_large(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    me = await make_user(db_session, 601)
    running, running_job = await make_repo(db_session, me, "running", status=RepoStatus.INDEXING)
    waiting, waiting_job = await make_repo(db_session, me, "waiting", status=RepoStatus.READY)
    waiting_job.error_code = "waiting_for_quota"
    big, big_job = await make_repo(db_session, me, "big", status=RepoStatus.FAILED)
    big_job.stage, big_job.error_code = JobStage.FAILED, "repo_too_large"
    await db_session.flush()

    async def detail(repo: Repository) -> dict[str, Any]:
        response = await client.get(f"/api/v1/repos/{repo.id}", headers=ME)
        assert response.status_code == 200
        body: dict[str, Any] = response.json()
        return body

    assert (await detail(running))["job"]["id"] == running_job.id
    assert (await detail(running))["job"]["stage"] == "embedding"
    assert (await detail(waiting))["job"]["error_code"] == "waiting_for_quota"
    assert (await detail(big))["job"]["too_large"] is True


async def test_one_repo_without_a_job_row_has_a_null_job(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    me = await make_user(db_session, 601)
    repo = Repository(
        owner="o",
        name="nojob",
        default_branch="main",
        commit_sha="e" * 40,
        status=RepoStatus.QUEUED,
    )
    db_session.add(repo)
    await db_session.flush()
    db_session.add(UserRepo(user_id=me.id, repo_id=repo.id))
    await db_session.flush()

    response = await client.get(f"/api/v1/repos/{repo.id}", headers=ME)
    assert response.status_code == 200
    assert response.json()["job"] is None
    assert response.json()["chunk_count"] == 0 and response.json()["languages"] == []


async def test_one_repo_access_follows_the_same_rules_as_before(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    me = await make_user(db_session, 601)
    await make_user(db_session, 602)
    private_to_me, _ = await make_repo(db_session, me, "mine", status=RepoStatus.QUEUED)
    public, _ = await make_repo(db_session, me, "public", status=RepoStatus.READY)
    await db_session.flush()

    # Someone else cannot see a repo that is not indexed yet, and gets a plain 404.
    hidden = await client.get(f"/api/v1/repos/{private_to_me.id}", headers=OTHER)
    assert hidden.status_code == 404 and hidden.json()["error"]["code"] == "not_found"
    # An indexed (public) repo stays readable by any signed-in user.
    shared = await client.get(f"/api/v1/repos/{public.id}", headers=OTHER)
    assert shared.status_code == 200 and shared.json()["id"] == public.id
    # A repo that does not exist is the same 404, and no token is a 401.
    assert (await client.get("/api/v1/repos/999999", headers=ME)).status_code == 404
    assert (await client.get(f"/api/v1/repos/{public.id}")).status_code == 401


async def test_loading_one_repo_takes_one_query_however_much_it_has(
    client: AsyncClient, db_session: AsyncSession, statements: list[str]
) -> None:
    me = await make_user(db_session, 601)
    seeded = await seed_repo(db_session, "wide", [f"v{i} = {i}" for i in range(20)])
    db_session.add_all(
        [
            UserRepo(user_id=me.id, repo_id=seeded.repo_id),
            IngestionJob(repo_id=seeded.repo_id, stage=JobStage.DONE, progress=100),
        ]
    )
    await db_session.flush()
    await client.get(f"/api/v1/repos/{seeded.repo_id}", headers=ME)  # creates the user row
    statements.clear()
    await client.get(f"/api/v1/repos/{seeded.repo_id}", headers=ME)
    selects = [sql for sql in statements if sql.lstrip().upper().startswith("SELECT")]
    # One for the signed-in user, one for the repository and everything beside it.
    assert len(selects) == 2


@pytest.fixture
def statements(db_session: AsyncSession) -> Iterator[list[str]]:
    """Every SQL statement run on the test connection."""
    seen: list[str] = []
    connection = db_session.bind.sync_connection  # type: ignore[union-attr]

    def record(*args: Any) -> None:
        seen.append(args[2])

    event.listen(connection, "before_cursor_execute", record)
    yield seen
    event.remove(connection, "before_cursor_execute", record)


async def test_the_number_of_queries_does_not_grow_with_the_number_of_repos(
    client: AsyncClient, db_session: AsyncSession, statements: list[str]
) -> None:
    me = await make_user(db_session, 601)
    await make_repo(db_session, me, "first")
    await db_session.flush()
    await listed(client)  # The first call also creates the user row; measure the second.
    statements.clear()
    await listed(client)
    with_one = len(statements)
    assert with_one > 0

    for index in range(7):
        seeded = await seed_repo(db_session, f"extra{index}", ["x = 1", "y = 2"])
        db_session.add(UserRepo(user_id=me.id, repo_id=seeded.repo_id))
    await db_session.flush()
    statements.clear()
    items = await listed(client)
    assert len(items) == 8
    assert len(statements) == with_one


def test_description_is_the_first_sentence() -> None:
    assert short_description("One. Two. Three.") == "One."
    assert short_description("  Spaced \n out   text.  Next.") == "Spaced out text."
    assert short_description("No full stop here") == "No full stop here"


def test_a_long_first_sentence_is_cut_at_a_word_with_an_ellipsis() -> None:
    text = "word " * 100
    result = short_description(text)
    assert result is not None
    assert result.endswith("\u2026") and len(result) <= DESCRIPTION_CHARS + 1
    assert not result[:-1].endswith(" ")


@pytest.mark.parametrize("value", [None, "", "   \n "])
def test_no_description_without_text(value: str | None) -> None:
    assert short_description(value) is None
