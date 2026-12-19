"""The tree, file, graph and analysis endpoints."""

from pathlib import Path

import pytest
import redis.asyncio as aioredis
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis.file_text import MAX_CONTENT_CHARS
from app.models import AnalysisKind, CodeChunk, FileNode, Repository, RepoStatus, User, UserRepo
from app.schemas.analysis import ComplexityReport
from app.services.analysis_store import save_analysis
from tests.indexing import index_directory
from tests.sample_repo import INDEXED_FILES, build_sample_repo
from tests.tokens import auth_headers

ME = auth_headers(github_id=701, login="me")
OTHER = auth_headers(github_id=702, login="other")


async def make_user(session: AsyncSession, github_id: int) -> User:
    user = User(github_id=github_id, login=f"u{github_id}")
    session.add(user)
    await session.flush()
    return user


async def make_repo(
    session: AsyncSession,
    owner: User | None,
    status: RepoStatus = RepoStatus.READY,
    name: str = "shop",
) -> Repository:
    repo = Repository(
        owner="o", name=name, default_branch="main", commit_sha="a" * 40, status=status
    )
    session.add(repo)
    await session.flush()
    if owner is not None:
        session.add(UserRepo(user_id=owner.id, repo_id=repo.id))
        await session.flush()
    return repo


@pytest.fixture
async def indexed(db_session: AsyncSession, tmp_path: Path) -> tuple[int, Path]:
    """The sample repo, indexed and READY, linked to user 701. Returns (repo id, folder)."""
    me = await make_user(db_session, 701)
    await make_user(db_session, 702)
    repo = await make_repo(db_session, me)
    root = build_sample_repo(tmp_path / "repo")
    await index_directory(db_session, repo.id, root)
    return repo.id, root


def url(repo_id: int, what: str) -> str:
    return f"/api/v1/repos/{repo_id}/{what}"


# ---- access (the same rules for every read) --------------------------------------------

READS = [
    "tree",
    "files?path=app/service.py",
    "graph",
    "analysis",
]


@pytest.mark.parametrize("what", READS)
async def test_reads_need_a_session(
    client: AsyncClient, indexed: tuple[int, Path], what: str
) -> None:
    response = await client.get(url(indexed[0], what))
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


@pytest.mark.parametrize("what", READS)
async def test_another_users_unfinished_repo_is_404_not_403(
    client: AsyncClient, db_session: AsyncSession, what: str
) -> None:
    mine = await make_user(db_session, 701)
    await make_user(db_session, 702)
    repo = await make_repo(db_session, mine, RepoStatus.INDEXING)
    response = await client.get(url(repo.id, what), headers=OTHER)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
    # The owner still sees it, whatever its state (a file lookup needs a real path).
    owner = await client.get(url(repo.id, what), headers=ME)
    assert owner.status_code == (404 if "files" in what else 200)


@pytest.mark.parametrize("what", READS)
async def test_anyone_can_read_an_indexed_public_repo(
    client: AsyncClient, indexed: tuple[int, Path], what: str
) -> None:
    assert (await client.get(url(indexed[0], what), headers=OTHER)).status_code == 200


@pytest.mark.parametrize("what", READS)
async def test_unknown_repo_is_404(
    client: AsyncClient, db_session: AsyncSession, what: str
) -> None:
    await make_user(db_session, 701)
    response = await client.get(url(999_999, what), headers=ME)
    assert response.status_code == 404 and response.json()["error"]["code"] == "not_found"


async def test_a_non_numeric_repo_id_is_a_validation_error(client: AsyncClient) -> None:
    response = await client.get("/api/v1/repos/abc/tree", headers=ME)
    assert response.status_code == 422 and response.json()["error"]["code"] == "validation_error"


async def test_reads_are_rate_limited(
    client: AsyncClient,
    indexed: tuple[int, Path],
    redis_client: aioredis.Redis,
    db_session: AsyncSession,
) -> None:
    user_id = await db_session.scalar(  # type: ignore[call-overload]
        __import__("sqlalchemy").select(User.id).where(User.github_id == 701)
    )
    await redis_client.set(f"rl:repo_read:{user_id}", 120, ex=60)  # The limit is 120 a minute
    blocked = await client.get(url(indexed[0], "tree"), headers=ME)
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "rate_limited"
    assert 1 <= int(blocked.headers["retry-after"]) <= 60


# ---- tree ------------------------------------------------------------------------------


async def test_tree(client: AsyncClient, indexed: tuple[int, Path]) -> None:
    response = await client.get(url(indexed[0], "tree"), headers=ME)
    assert response.status_code == 200
    body = response.json()
    assert body["repo_id"] == indexed[0] and body["file_count"] == len(INDEXED_FILES)
    root = body["root"]
    assert (root["name"], root["path"], root["kind"]) == ("", "", "dir")
    assert [(c["name"], c["kind"]) for c in root["children"]] == [
        ("app", "dir"),
        ("tests", "dir"),
        ("web", "dir"),
        ("package.json", "file"),
        ("pyproject.toml", "file"),
        ("README.md", "file"),
        ("requirements.txt", "file"),
    ]
    app = root["children"][0]
    service = next(c for c in app["children"] if c["name"] == "service.py")
    assert (service["path"], service["language"], service["loc"], service["complexity"]) == (
        "app/service.py",
        "python",
        64,
        23,
    )
    assert app["complexity"] == 23 and app["loc"] == sum(c["loc"] for c in app["children"])
    assert root["loc"] == sum(c["loc"] for c in root["children"])


# ---- files -----------------------------------------------------------------------------


def normalized(text: str) -> str:
    """The text as the endpoint returns it: no final newline, blank lines empty."""
    body = text[:-1] if text.endswith("\n") else text
    return "\n".join(line if line.strip() else "" for line in body.split("\n"))


@pytest.mark.parametrize("path", [p for p in INDEXED_FILES if p != "app/__init__.py"])
async def test_every_indexed_file_comes_back_exactly(
    client: AsyncClient, indexed: tuple[int, Path], path: str
) -> None:
    repo_id, root = indexed
    response = await client.get(url(repo_id, "files"), params={"path": path}, headers=ME)
    assert response.status_code == 200, path
    body = response.json()
    expected = (root / path).read_text(encoding="utf-8")
    assert body["content"] == normalized(expected)
    assert body["path"] == path and body["truncated"] is False
    assert body["loc"] == expected.count("\n") + (0 if expected.endswith("\n") else 1)


async def test_file_metadata_and_the_brace_chunks_leave_out(
    client: AsyncClient, indexed: tuple[int, Path]
) -> None:
    body = (
        await client.get(url(indexed[0], "files"), params={"path": "web/api.ts"}, headers=ME)
    ).json()
    assert (body["language"], body["loc"], body["complexity"]) == ("typescript", 18, 1)
    assert body["content"].splitlines()[-1] == "}"  # The class's closing brace
    service = (
        await client.get(url(indexed[0], "files"), params={"path": "app/service.py"}, headers=ME)
    ).json()
    assert service["complexity"] == 23 and service["language"] == "python"


async def test_an_empty_file_has_empty_content(
    client: AsyncClient, indexed: tuple[int, Path]
) -> None:
    body = (
        await client.get(url(indexed[0], "files"), params={"path": "app/__init__.py"}, headers=ME)
    ).json()
    assert (body["content"], body["loc"], body["truncated"]) == ("", 0, False)


async def test_unknown_files_and_filtered_files_are_404(
    client: AsyncClient, indexed: tuple[int, Path]
) -> None:
    for path in [
        "nope.py",
        "app/service.py/",
        "app",
        "node_modules/dep/index.js",
        "package-lock.json",
    ]:
        response = await client.get(url(indexed[0], "files"), params={"path": path}, headers=ME)
        assert response.status_code in (404, 422), path
    missing = await client.get(url(indexed[0], "files"), params={"path": "nope.py"}, headers=ME)
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "not_found"


@pytest.mark.parametrize(
    "path",
    [
        "../app/service.py",
        "../../etc/passwd",
        "app/../app/service.py",
        "/etc/passwd",
        "/app/service.py",
        "app\\service.py",
        "..\\..\\windows\\system32",
        "C:/Windows/win.ini",
        "app//service.py",
        "./app/service.py",
        "app/./service.py",
        "app/service.py\x00.txt",
        "app/service.py\n",
        "x" * 1025,
    ],
)
async def test_unsafe_paths_are_rejected_before_any_lookup(
    client: AsyncClient, indexed: tuple[int, Path], path: str
) -> None:
    response = await client.get(url(indexed[0], "files"), params={"path": path}, headers=ME)
    assert response.status_code == 422, path
    assert response.json()["error"]["code"] in ("invalid_path", "validation_error")


async def test_encoded_traversal_is_decoded_once_and_rejected(
    client: AsyncClient, indexed: tuple[int, Path]
) -> None:
    # Written into the URL itself, so the server decodes it to "../secret".
    raw = await client.get(url(indexed[0], "files") + "?path=%2e%2e/secret", headers=ME)
    assert raw.status_code == 422 and raw.json()["error"]["code"] == "invalid_path"
    # Sent as a value, the client encodes the percent sign: it is just an odd filename.
    literal = await client.get(
        url(indexed[0], "files"), params={"path": "%2e%2e/secret"}, headers=ME
    )
    assert literal.status_code == 404


async def test_path_is_required(client: AsyncClient, indexed: tuple[int, Path]) -> None:
    for query in ["", "?path="]:
        response = await client.get(url(indexed[0], "files") + query, headers=ME)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_error"


async def test_a_file_in_another_repo_is_not_reachable_through_this_one(
    client: AsyncClient, db_session: AsyncSession, indexed: tuple[int, Path]
) -> None:
    other_owner = await make_user(db_session, 703)
    second = await make_repo(db_session, other_owner, name="second")
    db_session.add(FileNode(repo_id=second.id, path="secret.py", language="python", loc=1))
    await db_session.flush()
    response = await client.get(url(indexed[0], "files"), params={"path": "secret.py"}, headers=ME)
    assert response.status_code == 404


async def test_a_huge_file_is_cut_at_a_whole_line(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    me = await make_user(db_session, 701)
    repo = await make_repo(db_session, me)
    line = "x" * 99
    count = (MAX_CONTENT_CHARS // 100) + 500
    node = FileNode(repo_id=repo.id, path="big.txt", language="text", loc=count)
    db_session.add(node)
    await db_session.flush()
    db_session.add(
        CodeChunk(
            repo_id=repo.id,
            file_id=node.id,
            path="big.txt",
            start_line=1,
            end_line=count,
            kind="window",
            content="\n".join([line] * count),
        )
    )
    await db_session.flush()
    body = (await client.get(url(repo.id, "files"), params={"path": "big.txt"}, headers=ME)).json()
    assert body["truncated"] is True and body["loc"] == count
    assert len(body["content"]) <= MAX_CONTENT_CHARS
    assert set(body["content"].split("\n")) == {line}  # Cut between lines, never inside one


# ---- graph -----------------------------------------------------------------------------


async def test_folder_graph(client: AsyncClient, indexed: tuple[int, Path]) -> None:
    body = (await client.get(url(indexed[0], "graph"), headers=ME)).json()
    nodes = {n["id"]: n for n in body["nodes"]}
    assert sorted(nodes) == ["folder:(root)", "folder:app", "folder:tests", "folder:web"]
    assert (body["depth"], body["expanded"], body["truncated"]) == (1, [], False)
    app = nodes["folder:app"]
    assert (app["kind"], app["max_ccn"]) == ("folder", 23)
    assert (
        app["internal_edges"] == 5
    )  # main->service, main->utils, models<->service, service->utils
    assert {(e["source"], e["target"], e["weight"]) for e in body["edges"]} == {
        ("folder:tests", "folder:app", 1)
    }


async def test_expanding_a_folder_and_adding_external_packages(
    client: AsyncClient, indexed: tuple[int, Path]
) -> None:
    body = (
        await client.get(
            url(indexed[0], "graph"),
            params={"expand": ["web"], "external": "true", "depth": 2},
            headers=ME,
        )
    ).json()
    ids = {n["id"] for n in body["nodes"]}
    assert {"file:web/a.ts", "file:web/b.ts", "file:web/components/Button.tsx"} <= ids
    assert {"pkg:axios", "pkg:react", "pkg:requests", "pkg:sys"} <= ids
    assert body["expanded"] == ["web"]
    cycle = {(e["source"], e["target"]): e["mutual"] for e in body["edges"]}
    assert cycle[("file:web/a.ts", "file:web/b.ts")] is True
    assert cycle[("file:web/api.ts", "file:web/format.ts")] is False


@pytest.mark.parametrize(
    "query",
    [
        {"depth": 0},
        {"depth": 6},
        {"depth": "x"},
        {"expand": ["../etc"]},
        {"expand": ["/abs"]},
        {"expand": ["a\\b"]},
        {"expand": [f"d{i}" for i in range(51)]},
    ],
)
async def test_bad_graph_parameters(
    client: AsyncClient, indexed: tuple[int, Path], query: dict[str, object]
) -> None:
    response = await client.get(url(indexed[0], "graph"), params=query, headers=ME)  # type: ignore[arg-type]
    assert response.status_code == 422
    assert response.json()["error"]["code"] in (
        "invalid_path",
        "validation_error",
        "invalid_expand",
    )


async def test_the_root_folder_can_be_expanded(
    client: AsyncClient, indexed: tuple[int, Path]
) -> None:
    body = (
        await client.get(url(indexed[0], "graph"), params={"expand": "(root)"}, headers=ME)
    ).json()
    assert "file:README.md" in {n["id"] for n in body["nodes"]}


# ---- analysis (read) -------------------------------------------------------------------


async def test_analysis_is_empty_before_anything_ran(
    client: AsyncClient, indexed: tuple[int, Path]
) -> None:
    body = (await client.get(url(indexed[0], "analysis"), headers=ME)).json()
    assert body == {
        "repo_id": indexed[0],
        "run": None,
        "commit_insights": None,
        "complexity": None,
        "hotspots": None,
        "risk": None,
        "updated_at": {},
        "notes": {},
    }


async def test_analysis_returns_what_is_stored_typed(
    client: AsyncClient, db_session: AsyncSession, indexed: tuple[int, Path]
) -> None:
    from app.services.complexity import build_complexity_report

    repo_id = indexed[0]
    report = await build_complexity_report(db_session, repo_id)
    await save_analysis(db_session, repo_id, AnalysisKind.COMPLEXITY, report)
    body = (await client.get(url(repo_id, "analysis"), headers=ME)).json()
    assert ComplexityReport.model_validate(body["complexity"]).flagged_total == 2
    assert [f["path"] for f in body["complexity"]["flagged"]] == ["app/service.py", "app/tables.py"]
    assert body["commit_insights"] is None and list(body["updated_at"]) == ["complexity"]


async def test_findings_in_an_outdated_shape_become_null_not_an_error(
    client: AsyncClient, db_session: AsyncSession, indexed: tuple[int, Path]
) -> None:
    class Legacy(BaseModel):
        old_field: int = 1

    await save_analysis(db_session, indexed[0], AnalysisKind.COMMIT_INSIGHTS, Legacy())
    response = await client.get(url(indexed[0], "analysis"), headers=ME)
    assert response.status_code == 200 and response.json()["commit_insights"] is None


# ---- analysis (re-run) -----------------------------------------------------------------


@pytest.fixture
def analysis_enqueued(app: FastAPI) -> list[int]:
    from app.api.deps import get_enqueue_analysis

    repo_ids: list[int] = []

    async def record(repo_id: int) -> None:
        repo_ids.append(repo_id)

    app.dependency_overrides[get_enqueue_analysis] = lambda: record
    return repo_ids


@pytest.fixture(autouse=True)
async def clean_run_keys(redis_client: aioredis.Redis) -> None:
    for key in [
        *await redis_client.keys("analysis:run:*"),
        *await redis_client.keys("analysis:lock:*"),
    ]:
        await redis_client.delete(key)
    for key in await redis_client.keys("rl:analysis_run:*"):
        await redis_client.delete(key)


async def test_rerun_is_accepted_and_queued(
    client: AsyncClient, indexed: tuple[int, Path], analysis_enqueued: list[int]
) -> None:
    response = await client.post(url(indexed[0], "analysis"), headers=ME)
    assert response.status_code == 202
    body = response.json()
    assert body["repo_id"] == indexed[0]
    assert body["run"]["state"] == "running" and body["run"]["finished_at"] is None
    assert analysis_enqueued == [indexed[0]]
    # The state shows up in the read endpoint right away.
    state = (await client.get(url(indexed[0], "analysis"), headers=ME)).json()["run"]
    assert state["state"] == "running"


async def test_a_second_rerun_while_one_is_running_is_409(
    client: AsyncClient, indexed: tuple[int, Path], analysis_enqueued: list[int]
) -> None:
    await client.post(url(indexed[0], "analysis"), headers=ME)
    again = await client.post(url(indexed[0], "analysis"), headers=ME)
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "analysis_in_progress"
    assert analysis_enqueued == [indexed[0]]  # Not queued twice


async def test_rerun_requires_having_imported_the_repo(
    client: AsyncClient, indexed: tuple[int, Path], analysis_enqueued: list[int]
) -> None:
    """Reading a public repo is open to everyone; making the server call GitHub is not."""
    response = await client.post(url(indexed[0], "analysis"), headers=OTHER)
    assert response.status_code == 404 and response.json()["error"]["code"] == "not_found"
    assert analysis_enqueued == []


async def test_rerun_needs_an_indexed_repo(
    client: AsyncClient, db_session: AsyncSession, analysis_enqueued: list[int]
) -> None:
    me = await make_user(db_session, 701)
    repo = await make_repo(db_session, me, RepoStatus.INDEXING)
    response = await client.post(url(repo.id, "analysis"), headers=ME)
    assert response.status_code == 409 and response.json()["error"]["code"] == "repo_not_ready"
    assert analysis_enqueued == []


async def test_a_queue_failure_is_503_and_releases_the_lock(
    app: FastAPI, client: AsyncClient, indexed: tuple[int, Path]
) -> None:
    from app.api.deps import get_enqueue_analysis

    async def broken(repo_id: int) -> None:
        raise ConnectionError("broker down")

    app.dependency_overrides[get_enqueue_analysis] = lambda: broken
    failed = await client.post(url(indexed[0], "analysis"), headers=ME)
    assert failed.status_code == 503 and failed.json()["error"]["code"] == "queue_unavailable"

    queued: list[int] = []

    async def working(repo_id: int) -> None:
        queued.append(repo_id)

    app.dependency_overrides[get_enqueue_analysis] = lambda: working
    assert (await client.post(url(indexed[0], "analysis"), headers=ME)).status_code == 202
    assert queued == [indexed[0]]


async def test_rerun_is_rate_limited_per_hour(
    client: AsyncClient,
    indexed: tuple[int, Path],
    analysis_enqueued: list[int],
    redis_client: aioredis.Redis,
) -> None:
    for _ in range(5):
        assert (await client.post(url(indexed[0], "analysis"), headers=ME)).status_code == 202
        await redis_client.delete(f"analysis:lock:{indexed[0]}")  # Pretend the run finished
    blocked = await client.post(url(indexed[0], "analysis"), headers=ME)
    assert blocked.status_code == 429 and blocked.json()["error"]["code"] == "rate_limited"
    assert int(blocked.headers["retry-after"]) > 60
    assert len(analysis_enqueued) == 5


async def test_rerun_needs_a_session(client: AsyncClient, indexed: tuple[int, Path]) -> None:
    assert (await client.post(url(indexed[0], "analysis"))).status_code == 401


async def test_every_error_body_has_the_standard_shape(
    client: AsyncClient, indexed: tuple[int, Path]
) -> None:
    checks: list[tuple[str, int]] = [
        (url(999999, "tree"), 404),
        (url(indexed[0], "files") + "?path=../x", 422),
        (url(indexed[0], "graph") + "?depth=9", 422),
        ("/api/v1/repos/abc/analysis", 422),
    ]
    for path, status in checks:
        response = await client.get(path, headers=ME)
        assert response.status_code == status
        error = response.json()["error"]
        assert set(error) == {"code", "message"} and error["code"] and error["message"]
