from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import IngestionJob, JobStage, Repository, RepoStatus, User, UserRepo
from tests.tokens import auth_headers

ME = auth_headers(github_id=601, login="me")
OTHER = auth_headers(github_id=602, login="other")


async def make_user(session: AsyncSession, github_id: int) -> User:
    user = User(github_id=github_id, login=f"u{github_id}")
    session.add(user)
    await session.flush()
    return user


async def make_repo(
    session: AsyncSession,
    owner: User,
    name: str = "flask",
    status: RepoStatus = RepoStatus.QUEUED,
    sha: str = "a" * 40,
) -> tuple[Repository, IngestionJob]:
    repo = Repository(
        user_id=owner.id,
        owner="pallets",
        name=name,
        default_branch="main",
        commit_sha=sha,
        status=status,
    )
    session.add(repo)
    await session.flush()
    session.add(UserRepo(user_id=owner.id, repo_id=repo.id))
    job = IngestionJob(repo_id=repo.id, stage=JobStage.EMBEDDING, progress=40)
    session.add(job)
    await session.flush()
    return repo, job


async def test_list_returns_only_my_repos_newest_first(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    me = await make_user(db_session, 601)
    other = await make_user(db_session, 602)
    first, _ = await make_repo(db_session, me, "one")
    second, _ = await make_repo(db_session, me, "two")
    await make_repo(db_session, other, "theirs")

    response = await client.get("/api/v1/repos", headers=ME)
    assert response.status_code == 200
    body = response.json()
    assert [item["id"] for item in body["items"]] == [second.id, first.id]
    assert body["total"] == 2
    assert (body["limit"], body["offset"]) == (20, 0)
    assert body["items"][0]["status"] == "queued"


async def test_list_pagination(client: AsyncClient, db_session: AsyncSession) -> None:
    me = await make_user(db_session, 601)
    repos = [(await make_repo(db_session, me, f"r{i}"))[0] for i in range(5)]
    newest_first = [repo.id for repo in reversed(repos)]

    page = await client.get("/api/v1/repos?limit=2&offset=2", headers=ME)
    assert [item["id"] for item in page.json()["items"]] == newest_first[2:4]
    assert page.json()["total"] == 5

    past_end = await client.get("/api/v1/repos?limit=2&offset=10", headers=ME)
    assert past_end.json()["items"] == []


async def test_list_rejects_bad_paging(client: AsyncClient) -> None:
    for query in ("limit=0", "limit=101", "offset=-1", "limit=abc"):
        response = await client.get(f"/api/v1/repos?{query}", headers=ME)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_error"


async def test_list_for_new_user_is_empty(client: AsyncClient) -> None:
    response = await client.get("/api/v1/repos", headers=ME)
    assert response.json() == {"items": [], "total": 0, "limit": 20, "offset": 0}


async def test_get_my_repo(client: AsyncClient, db_session: AsyncSession) -> None:
    me = await make_user(db_session, 601)
    repo, _ = await make_repo(db_session, me)
    response = await client.get(f"/api/v1/repos/{repo.id}", headers=ME)
    assert response.status_code == 200
    assert response.json()["id"] == repo.id
    assert response.json()["commit_sha"] == "a" * 40


async def test_other_users_repo_is_404_not_403(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    me = await make_user(db_session, 601)
    repo, job = await make_repo(db_session, me)
    for path in (f"/api/v1/repos/{repo.id}", f"/api/v1/jobs/{job.id}"):
        response = await client.get(path, headers=OTHER)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "not_found"


async def test_unknown_ids_are_404(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/repos/999999", headers=ME)).status_code == 404
    assert (await client.get("/api/v1/jobs/999999", headers=ME)).status_code == 404


async def test_indexed_repo_is_readable_by_anyone_signed_in(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    me = await make_user(db_session, 601)
    repo, job = await make_repo(db_session, me, status=RepoStatus.READY)
    assert (await client.get(f"/api/v1/repos/{repo.id}", headers=OTHER)).status_code == 200
    assert (await client.get(f"/api/v1/jobs/{job.id}", headers=OTHER)).status_code == 200
    # But it is not in their own list until they import it.
    assert (await client.get("/api/v1/repos", headers=OTHER)).json()["total"] == 0


async def test_linked_repo_is_readable_before_it_is_ready(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    me = await make_user(db_session, 601)
    other = await make_user(db_session, 602)
    repo, job = await make_repo(db_session, me)
    db_session.add(UserRepo(user_id=other.id, repo_id=repo.id))
    await db_session.flush()
    assert (await client.get(f"/api/v1/repos/{repo.id}", headers=OTHER)).status_code == 200
    assert (await client.get(f"/api/v1/jobs/{job.id}", headers=OTHER)).status_code == 200
    assert (await client.get("/api/v1/repos", headers=OTHER)).json()["total"] == 1


async def test_get_job(client: AsyncClient, db_session: AsyncSession) -> None:
    me = await make_user(db_session, 601)
    repo, job = await make_repo(db_session, me)
    job.error = None
    response = await client.get(f"/api/v1/jobs/{job.id}", headers=ME)
    assert response.status_code == 200
    assert response.json() == {
        "id": job.id,
        "repo_id": repo.id,
        "stage": "embedding",
        "progress": 40,
        "error_code": None,
        "error": None,
        "chunks_total": None,
        "chunks_keyword_only": None,
        "chunks_capped": None,
        "chunks_embedded": None,
        "chunks_to_embed": None,
        "too_large": False,
    }


async def test_get_job_reports_the_embedding_policy_counts(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    me = await make_user(db_session, 601)
    _, job = await make_repo(db_session, me)
    job.chunks_total, job.chunks_keyword_only, job.chunks_capped = 1803, 815, 0
    await db_session.flush()
    body = (await client.get(f"/api/v1/jobs/{job.id}", headers=ME)).json()
    assert (body["chunks_total"], body["chunks_keyword_only"], body["chunks_capped"]) == (
        1803,
        815,
        0,
    )


async def test_reads_require_a_session(client: AsyncClient) -> None:
    for path in ("/api/v1/repos", "/api/v1/repos/1", "/api/v1/jobs/1"):
        assert (await client.get(path)).status_code == 401


async def test_non_integer_id_is_422(client: AsyncClient) -> None:
    response = await client.get("/api/v1/repos/abc", headers=ME)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


async def test_failed_job_exposes_only_the_safe_message(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    me = await make_user(db_session, 601)
    _, job = await make_repo(db_session, me)
    job.stage, job.error_code = JobStage.FAILED, "internal_error"
    job.error = "Indexing failed unexpectedly. Please try again."
    await db_session.flush()
    body = (await client.get(f"/api/v1/jobs/{job.id}", headers=ME)).json()
    assert (body["stage"], body["error_code"]) == ("failed", "internal_error")
    assert "Traceback" not in body["error"]


async def test_delete_removes_only_my_link_and_keeps_the_shared_repo(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    me = await make_user(db_session, 601)
    other = await make_user(db_session, 602)
    repo, job = await make_repo(db_session, me, status=RepoStatus.READY)
    db_session.add(UserRepo(user_id=other.id, repo_id=repo.id))
    await db_session.flush()

    response = await client.delete(f"/api/v1/repos/{repo.id}", headers=ME)
    assert response.status_code == 204
    assert response.content == b""

    mine = await client.get("/api/v1/repos", headers=ME)
    theirs = await client.get("/api/v1/repos", headers=OTHER)
    assert mine.json()["items"] == []
    assert [item["id"] for item in theirs.json()["items"]] == [repo.id]

    # The shared rows are untouched.
    assert await db_session.get(Repository, repo.id) is not None
    assert await db_session.get(IngestionJob, job.id) is not None


async def test_deleting_twice_or_a_repo_not_in_my_list_is_404(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    me = await make_user(db_session, 601)
    other = await make_user(db_session, 602)
    mine, _ = await make_repo(db_session, me, "mine", status=RepoStatus.READY)
    theirs, _ = await make_repo(db_session, other, "theirs", status=RepoStatus.READY)

    assert (await client.delete(f"/api/v1/repos/{mine.id}", headers=ME)).status_code == 204
    again = await client.delete(f"/api/v1/repos/{mine.id}", headers=ME)
    # A ready repo is readable by anyone, but it is not in my list, so there is nothing to remove.
    not_mine = await client.delete(f"/api/v1/repos/{theirs.id}", headers=ME)
    unknown = await client.delete("/api/v1/repos/999999999", headers=ME)
    assert [r.status_code for r in (again, not_mine, unknown)] == [404, 404, 404]
    assert again.json()["error"]["code"] == "not_found"
    assert await db_session.get(UserRepo, (other.id, theirs.id)) is not None


async def test_delete_needs_a_token(client: AsyncClient) -> None:
    assert (await client.delete("/api/v1/repos/1")).status_code == 401
