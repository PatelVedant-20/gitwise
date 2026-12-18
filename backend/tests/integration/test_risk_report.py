"""The risk report: outdated dependencies, untested folders and secrets."""

import json
import logging

import httpx
import pytest
import respx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis.registry import NPM_URL, PYPI_URL, RegistryClient
from app.models import Analysis, AnalysisKind, FileNode, Repository, RepoStatus
from app.schemas.analysis import RiskReport
from app.services.risk import (
    MAX_MANIFEST_CHARS,
    MAX_MANIFESTS,
    MAX_SECRETS,
    ScanCollector,
    assess_dependencies,
    build_risk_report,
    run_risk_report,
)
from tests.sample_repo import FAKE_PASSWORD, FIXTURE_DIR, fake_secrets

NPM_LATEST = {
    "axios": "1.7.9",
    "express": "5.1.0",
    "lodash": "4.17.21",
    "react": "19.1.0",
    "typescript": "5.7.2",
}
PYPI_LATEST = {"flask": "3.1.0", "requests": "2.32.3", "pydantic": "2.10.0"}


def sample_manifests() -> dict[str, str]:
    names = ["package.json", "requirements.txt", "pyproject.toml"]
    return {name: (FIXTURE_DIR / name).read_text() for name in names}


def mock_registries(**overrides: str | int) -> None:
    for name, version in NPM_LATEST.items():
        respx.get(f"{NPM_URL}/{name}/latest").respond(json={"version": version})
    for name, version in PYPI_LATEST.items():
        respx.get(f"{PYPI_URL}/{name}/json").respond(json={"info": {"version": version}})
    for name, status in overrides.items():
        route = f"{NPM_URL}/{name}/latest" if name in NPM_LATEST else f"{PYPI_URL}/{name}/json"
        respx.get(route).respond(int(status))


def registry() -> RegistryClient:
    return RegistryClient(httpx.AsyncClient(timeout=2.0))


# ---- dependencies ----------------------------------------------------------------------


@respx.mock
async def test_sample_dependencies_with_a_mocked_registry() -> None:
    mock_registries()
    statuses = await assess_dependencies(registry(), sample_manifests())

    assert [(s.name, s.status, s.majors_behind) for s in statuses] == [
        ("express", "outdated", 2),  # ^3 against 5
        ("flask", "outdated", 2),  # 1.1.2 against 3.1.0
        ("react", "outdated", 2),  # ^17 against 19
        ("axios", "ok", 0),
        ("lodash", "ok", 0),
        ("pydantic", "ok", 0),
        ("requests", "ok", 0),
        ("typescript", "ok", 0),
        ("click", "unpinned", None),  # >=7.0 allows the latest
        ("django", "unpinned", None),
    ]
    flask = next(s for s in statuses if s.name == "flask")
    assert (flask.ecosystem, flask.manifest, flask.spec) == ("pypi", "requirements.txt", "==1.1.2")
    assert (flask.declared, flask.latest) == ("1.1.2", "3.1.0")
    react = next(s for s in statuses if s.name == "react")
    assert (react.spec, react.declared, react.latest) == ("^17.0.2", "17.0.2", "19.1.0")


@respx.mock
async def test_unpinned_requirements_are_never_looked_up() -> None:
    mock_registries()
    await assess_dependencies(registry(), sample_manifests())
    hosts = sorted(str(c.request.url) for c in respx.calls)
    assert len(hosts) == 8  # Five npm and three PyPI packages: not click, not django
    assert not any("click" in url or "django" in url for url in hosts)


@respx.mock
async def test_one_major_behind_is_not_outdated() -> None:
    respx.get(f"{NPM_URL}/react/latest").respond(json={"version": "18.3.1"})
    manifests = {"package.json": json.dumps({"dependencies": {"react": "^17.0.2"}})}
    [react] = await assess_dependencies(registry(), manifests)
    assert (react.status, react.majors_behind) == ("ok", 1)


@respx.mock
async def test_a_dead_registry_leaves_unknown_not_an_error() -> None:
    respx.route().mock(side_effect=httpx.ConnectError("down"))
    statuses = await assess_dependencies(registry(), sample_manifests())
    by_status = {s.status for s in statuses}
    assert by_status == {"unknown", "unpinned"}
    assert all(s.latest is None for s in statuses)


@respx.mock
async def test_unmocked_requests_also_just_mean_unknown() -> None:
    # No routes at all: respx raises for every request. The analysis must still finish.
    statuses = await assess_dependencies(registry(), sample_manifests())
    assert {s.status for s in statuses} == {"unknown", "unpinned"}


@respx.mock
async def test_one_missing_package_does_not_affect_the_others() -> None:
    mock_registries(express=404)
    statuses = {s.name: s.status for s in await assess_dependencies(registry(), sample_manifests())}
    assert statuses["express"] == "unknown"
    assert statuses["react"] == "outdated" and statuses["axios"] == "ok"


@respx.mock
async def test_a_package_in_two_manifests_is_looked_up_once() -> None:
    route = respx.get(f"{NPM_URL}/react/latest").respond(json={"version": "19.0.0"})
    manifests = {
        "package.json": json.dumps({"dependencies": {"react": "^17.0.0"}}),
        "web/package.json": json.dumps({"dependencies": {"react": "^18.0.0"}}),
    }
    statuses = await assess_dependencies(registry(), manifests)
    assert route.call_count == 1
    assert sorted((s.manifest, s.status) for s in statuses) == [
        ("package.json", "outdated"),
        ("web/package.json", "ok"),
    ]


@respx.mock
async def test_hostile_package_names_in_a_manifest_make_no_request() -> None:
    route = respx.route().respond(json={"version": "1.0.0"})
    manifests = {
        "requirements.txt": "../../etc/passwd==1.0\n",
        "package.json": json.dumps(
            {"dependencies": {"http://evil.example/x": "1.0.0", "a/b/c": "1.0.0"}}
        ),
    }
    statuses = await assess_dependencies(registry(), manifests)
    assert route.call_count == 0
    assert {s.status for s in statuses} <= {"unknown", "unpinned"}


async def test_no_manifests_no_dependencies() -> None:
    assert await assess_dependencies(registry(), {}) == []
    assert await assess_dependencies(registry(), {"package.json": "{broken"}) == []


# ---- the collector ---------------------------------------------------------------------


def test_collector_keeps_manifests_and_finds_secrets() -> None:
    scan = ScanCollector()
    scan.add_file("package.json", "{}")
    scan.add_file("app/main.py", "print('hi')\n")
    scan.add_file("app/cfg.py", f"x = 1\nDB_PASSWORD = '{FAKE_PASSWORD}'\n")
    assert list(scan.manifests) == ["package.json"]
    assert [(f.path, f.line, f.type) for f in scan.secrets] == [("app/cfg.py", 2, "generic_secret")]
    assert scan.secrets_total == 1


def test_collector_limits() -> None:
    scan = ScanCollector()
    for i in range(MAX_MANIFESTS + 5):
        scan.add_file(f"p{i}/package.json", "{}")
    scan.add_file("big/package.json", " " * (MAX_MANIFEST_CHARS + 1))
    assert len(scan.manifests) == MAX_MANIFESTS and "big/package.json" not in scan.manifests

    key = fake_secrets()["aws_access_key"]
    for i in range(MAX_SECRETS // 10 + 30):
        scan.add_file(f"f{i}.py", "\n".join(f"k{n} = '{key}'" for n in range(10)))
    assert len(scan.secrets) == MAX_SECRETS
    assert scan.secrets_total == (MAX_SECRETS // 10 + 30) * 10  # The true count is kept


# ---- the report ------------------------------------------------------------------------


async def make_repo(session: AsyncSession) -> Repository:
    repo = Repository(
        owner="o", name="n", default_branch="main", commit_sha="a" * 40, status=RepoStatus.READY
    )
    session.add(repo)
    await session.flush()
    return repo


def add_files(session: AsyncSession, repo: Repository, files: list[tuple[str, str, int]]) -> None:
    for path, language, loc in files:
        session.add(FileNode(repo_id=repo.id, path=path, language=language, loc=loc))


@respx.mock
async def test_report_combines_all_three_checks(db_session: AsyncSession) -> None:
    mock_registries()
    repo = await make_repo(db_session)
    add_files(
        db_session,
        repo,
        [
            ("app/service.py", "python", 64),
            ("tests/test_service.py", "python", 5),
            ("web/api.ts", "typescript", 18),
            ("web/format.ts", "typescript", 5),
            ("README.md", "markdown", 4),
        ],
    )
    await db_session.flush()
    scan = ScanCollector()
    for name, text in sample_manifests().items():
        scan.add_file(name, text)
    scan.add_file("app/dev.py", f"password = '{FAKE_PASSWORD}'\n")

    report = await build_risk_report(db_session, repo.id, scan, registry())
    assert (report.dependencies_total, report.outdated_total) == (10, 3)
    assert [(f.folder, f.source_files, f.loc) for f in report.untested_folders] == [("web", 2, 23)]
    assert report.untested_total == 1
    assert [(s.path, s.line, s.type) for s in report.secrets] == [
        ("app/dev.py", 1, "generic_secret")
    ]
    assert report.secrets_total == 1


@respx.mock
async def test_run_saves_one_risk_row_and_never_stores_secret_values(
    db_session: AsyncSession, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    mock_registries()
    repo = await make_repo(db_session)
    repo_id = repo.id
    secrets = fake_secrets()
    scan = ScanCollector()
    scan.add_file(
        "app/keys.py", "\n".join(f"v{i} = '{value}'" for i, value in enumerate(secrets.values()))
    )
    scan.add_file("app/cfg.py", f"DB_PASSWORD = '{FAKE_PASSWORD}'")

    await run_risk_report(db_session, repo_id, scan, registry())
    await run_risk_report(db_session, repo_id, scan, registry())  # A re-run replaces

    rows = list(await db_session.scalars(select(Analysis).where(Analysis.repo_id == repo_id)))
    assert [r.kind for r in rows] == [AnalysisKind.RISK]
    stored = json.dumps(rows[0].findings)
    report = RiskReport.model_validate(rows[0].findings)
    assert report.secrets_total == len(secrets) + 1
    for value in [*secrets.values(), FAKE_PASSWORD]:
        assert value not in stored and value not in caplog.text
