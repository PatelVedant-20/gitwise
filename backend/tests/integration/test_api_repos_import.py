import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_enqueue_ingest
from app.models import IngestionJob, JobStage, Repository, RepoStatus, User
from tests.github_mocks import SHA_A, SHA_B, mock_github
from tests.tokens import auth_headers

URL = {"url": "https://github.com/pallets/flask"}
HEADERS = auth_headers(github_id=501, login="importer")


async def test_new_import_returns_202_and_enqueues(
    client: AsyncClient, db_session: AsyncSession, enqueued: list[int]
) -> None:
    with mock_github():
        response = await client.post("/api/v1/repos", json=URL, headers=HEADERS)
    assert response.status_code == 202
    body = response.json()
    assert enqueued == [body["job_id"]]

    repo = await db_session.get(Repository, body["repo_id"])
    job = await db_session.get(IngestionJob, body["job_id"])
    assert repo is not None and job is not None
    assert (repo.owner, repo.name, repo.commit_sha) == ("pallets", "flask", SHA_A)
    assert repo.status == RepoStatus.QUEUED
    assert (repo.size_kb, repo.file_count) == (1024, 10)
    assert (job.stage, job.progress, job.repo_id) == (JobStage.QUEUED, 0, repo.id)
    assert body["repo"]["status"] == "queued"


async def test_url_is_normalized_and_canonical_casing_stored(
    client: AsyncClient, db_session: AsyncSession, enqueued: list[int]
) -> None:
    with mock_github(alias="Pallets/Flask"):
        response = await client.post(
            "/api/v1/repos",
            json={"url": "https://github.com/Pallets/Flask.git/tree/main/src"},
            headers=HEADERS,
        )
    assert response.status_code == 202
    assert (response.json()["repo"]["owner"], response.json()["repo"]["name"]) == (
        "pallets",
        "flask",
    )


async def test_same_sha_already_indexed_returns_200_without_enqueue(
    client: AsyncClient, db_session: AsyncSession, enqueued: list[int]
) -> None:
    with mock_github():
        first = await client.post("/api/v1/repos", json=URL, headers=HEADERS)
    repo = await db_session.get(Repository, first.json()["repo_id"])
    assert repo is not None
    repo.status = RepoStatus.READY
    await db_session.flush()
    enqueued.clear()

    with mock_github():
        second = await client.post("/api/v1/repos", json=URL, headers=HEADERS)
    assert second.status_code == 200
    assert second.json()["repo_id"] == first.json()["repo_id"]
    assert second.json()["repo"]["status"] == "ready"
    assert enqueued == []


async def test_new_commit_creates_a_new_repo_row(
    client: AsyncClient, db_session: AsyncSession, enqueued: list[int]
) -> None:
    with mock_github(sha=SHA_A):
        first = await client.post("/api/v1/repos", json=URL, headers=HEADERS)
    with mock_github(sha=SHA_B):
        second = await client.post("/api/v1/repos", json=URL, headers=HEADERS)
    assert (first.status_code, second.status_code) == (202, 202)
    assert first.json()["repo_id"] != second.json()["repo_id"]
    assert len(enqueued) == 2


async def test_repeat_import_while_queued_reuses_the_job(
    client: AsyncClient, enqueued: list[int]
) -> None:
    with mock_github():
        first = await client.post("/api/v1/repos", json=URL, headers=HEADERS)
        second = await client.post("/api/v1/repos", json=URL, headers=HEADERS)
    assert second.status_code == 202
    assert second.json()["job_id"] == first.json()["job_id"]
    assert len(enqueued) == 1


async def test_other_users_import_of_a_running_commit_shares_the_job(
    client: AsyncClient, enqueued: list[int]
) -> None:
    other_headers = auth_headers(github_id=502, login="other")
    with mock_github():
        first = await client.post("/api/v1/repos", json=URL, headers=HEADERS)
        other = await client.post("/api/v1/repos", json=URL, headers=other_headers)
    assert other.status_code == 202
    assert other.json()["job_id"] == first.json()["job_id"]
    assert len(enqueued) == 1
    # Both can follow the job and see the repo in their own list.
    for headers in (HEADERS, other_headers):
        job = await client.get(f"/api/v1/jobs/{first.json()['job_id']}", headers=headers)
        assert job.status_code == 200
        listing = await client.get("/api/v1/repos", headers=headers)
        assert [r["id"] for r in listing.json()["items"]] == [first.json()["repo_id"]]


async def test_second_user_importing_an_indexed_repo_sees_it_in_their_list(
    client: AsyncClient, db_session: AsyncSession, enqueued: list[int]
) -> None:
    other_headers = auth_headers(github_id=503, login="second")
    with mock_github():
        first = await client.post("/api/v1/repos", json=URL, headers=HEADERS)
    repo = await db_session.get(Repository, first.json()["repo_id"])
    assert repo is not None
    repo.status = RepoStatus.READY
    await db_session.flush()
    enqueued.clear()

    assert (await client.get("/api/v1/repos", headers=other_headers)).json()["total"] == 0
    with mock_github():
        second = await client.post("/api/v1/repos", json=URL, headers=other_headers)
    assert second.status_code == 200
    assert enqueued == []
    listing = await client.get("/api/v1/repos", headers=other_headers)
    assert [r["id"] for r in listing.json()["items"]] == [repo.id]
    # Importing again does not duplicate the link.
    with mock_github():
        await client.post("/api/v1/repos", json=URL, headers=other_headers)
    assert (await client.get("/api/v1/repos", headers=other_headers)).json()["total"] == 1


async def test_deleting_the_first_importer_keeps_the_shared_repo(
    client: AsyncClient, db_session: AsyncSession, enqueued: list[int]
) -> None:
    other_headers = auth_headers(github_id=504, login="kept")
    with mock_github():
        first = await client.post("/api/v1/repos", json=URL, headers=HEADERS)
        await client.post("/api/v1/repos", json=URL, headers=other_headers)
    await db_session.execute(text("DELETE FROM users WHERE github_id = 501"))
    listing = await client.get("/api/v1/repos", headers=other_headers)
    assert [r["id"] for r in listing.json()["items"]] == [first.json()["repo_id"]]


async def test_failed_import_is_retried(
    client: AsyncClient, db_session: AsyncSession, enqueued: list[int]
) -> None:
    with mock_github():
        first = await client.post("/api/v1/repos", json=URL, headers=HEADERS)
    repo = await db_session.get(Repository, first.json()["repo_id"])
    job = await db_session.get(IngestionJob, first.json()["job_id"])
    assert repo is not None and job is not None
    repo.status, job.stage, job.error = RepoStatus.FAILED, JobStage.FAILED, "boom"
    await db_session.flush()

    # A different user retrying a failed import gets their own link to it.
    retrier = auth_headers(github_id=505, login="retrier")
    with mock_github():
        retry = await client.post("/api/v1/repos", json=URL, headers=retrier)
    assert retry.status_code == 202
    assert retry.json()["job_id"] == first.json()["job_id"]
    await db_session.refresh(job)
    await db_session.refresh(repo)
    assert (job.stage, job.error, repo.status) == (JobStage.QUEUED, None, RepoStatus.QUEUED)
    assert len(enqueued) == 2
    assert (await client.get("/api/v1/repos", headers=retrier)).json()["total"] == 1
    assert (await client.get("/api/v1/repos", headers=HEADERS)).json()["total"] == 1


async def test_oversized_repo_is_422_repo_too_large(
    client: AsyncClient, db_session: AsyncSession, enqueued: list[int]
) -> None:
    with mock_github(size_kb=51 * 1024):
        response = await client.post("/api/v1/repos", json=URL, headers=HEADERS)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "repo_too_large"
    assert "50 MB" in response.json()["error"]["message"]
    assert enqueued == []
    assert await db_session.scalar(select(func.count()).select_from(Repository)) == 0


@pytest.mark.parametrize(("files", "truncated"), [(5001, False), (10, True)])
async def test_too_many_files_is_422_repo_too_large(
    client: AsyncClient, enqueued: list[int], files: int, truncated: bool
) -> None:
    with mock_github(files=files, truncated=truncated):
        response = await client.post("/api/v1/repos", json=URL, headers=HEADERS)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "repo_too_large"
    assert enqueued == []


async def test_size_at_the_limit_is_allowed(client: AsyncClient, enqueued: list[int]) -> None:
    with mock_github(size_kb=50 * 1024, files=5000):
        response = await client.post("/api/v1/repos", json=URL, headers=HEADERS)
    assert response.status_code == 202


async def test_private_repo_is_rejected(client: AsyncClient, enqueued: list[int]) -> None:
    with mock_github(private=True):
        response = await client.post("/api/v1/repos", json=URL, headers=HEADERS)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "repo_private"


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com.evil.com/pallets/flask",
        "http://github.com/pallets/flask",
        "https://github.com/pallets",
    ],
)
async def test_bad_url_is_422_and_makes_no_github_call(
    client: AsyncClient, enqueued: list[int], url: str
) -> None:
    with mock_github() as router:
        response = await client.post("/api/v1/repos", json={"url": url}, headers=HEADERS)
        assert not router.calls
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


async def test_requires_a_session(client: AsyncClient) -> None:
    response = await client.post("/api/v1/repos", json=URL)
    assert response.status_code == 401


async def test_rate_limit_blocks_the_sixth_call(client: AsyncClient, enqueued: list[int]) -> None:
    with mock_github():
        for _ in range(5):
            assert (
                await client.post("/api/v1/repos", json=URL, headers=HEADERS)
            ).status_code == 202
        blocked = await client.post("/api/v1/repos", json=URL, headers=HEADERS)
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "rate_limited"
    assert int(blocked.headers["Retry-After"]) >= 1


async def test_daily_quota_returns_429_with_retry_after(
    client: AsyncClient, redis_client: object, enqueued: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "daily_import_quota", 2)
    with mock_github():
        for _ in range(2):
            await client.post("/api/v1/repos", json=URL, headers=HEADERS)
        blocked = await client.post("/api/v1/repos", json=URL, headers=HEADERS)
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "quota_exceeded"
    assert int(blocked.headers["Retry-After"]) >= 1


async def test_enqueue_failure_marks_the_job_failed(
    app: FastAPI, client: AsyncClient, db_session: AsyncSession
) -> None:
    async def broken(job_id: int) -> None:
        raise ConnectionError("redis is down")

    app.dependency_overrides[get_enqueue_ingest] = lambda: broken
    with mock_github():
        response = await client.post("/api/v1/repos", json=URL, headers=HEADERS)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "queue_unavailable"
    repo = await db_session.scalar(select(Repository))
    job = await db_session.scalar(select(IngestionJob))
    assert repo is not None and job is not None
    assert (repo.status, job.stage) == (RepoStatus.FAILED, JobStage.FAILED)


async def test_import_creates_the_user_row(client: AsyncClient, db_session: AsyncSession) -> None:
    with mock_github():
        await client.post("/api/v1/repos", json=URL, headers=HEADERS)
    assert await db_session.scalar(select(User).where(User.github_id == 501)) is not None
