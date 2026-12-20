"""The registry agrees with the question files, and the measuring tool reports what it finds."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import httpx
import pytest

from evaluation import measure as measure_module
from evaluation.questions import QUESTION_DIR, load, load_all
from evaluation.repos import REPOS, by_name


def test_every_repository_has_one_question_file_with_the_same_commit() -> None:
    sets = {s.repo: s for s in load_all()}
    assert sorted(sets) == sorted(r.name for r in REPOS)
    for repo in REPOS:
        qs = load(QUESTION_DIR / repo.question_file)
        assert (qs.repo, qs.sha, qs.licence) == (repo.name, repo.sha, repo.licence)


def test_repositories_fit_the_free_embedding_budget() -> None:
    for repo in REPOS:
        assert len(repo.sha) == 40
        assert repo.licence == "MIT"
        assert 100 <= repo.embedded <= 300
        assert repo.embedded <= repo.chunks


def test_by_name_accepts_the_full_or_short_name() -> None:
    assert by_name("kvesteri/validators") is by_name("validators")
    assert by_name("uuid").owner == "uuidjs"
    with pytest.raises(KeyError):
        by_name("pallets/flask")


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_licence_of_reads_the_spdx_id() -> None:
    async with _client(lambda r: httpx.Response(200, json={"license": {"spdx_id": "MIT"}})) as c:
        assert await measure_module.licence_of(c, "o", "n") == "MIT"
    async with _client(lambda r: httpx.Response(200, json={"license": None})) as c:
        assert await measure_module.licence_of(c, "o", "n") == "none"
    async with _client(lambda r: httpx.Response(404)) as c:
        assert await measure_module.licence_of(c, "o", "n") == "unknown"


async def test_measure_counts_files_chunks_and_embedded_texts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text("def a():\n    return 1\n\n\ndef b():\n    return 2\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("def test_a():\n    assert True\n")
    (tmp_path / "README.md").write_text("# Title\n\nSome words about it.\n")

    @contextlib.asynccontextmanager
    async def snapshot(*_args: object, **_kwargs: object) -> AsyncIterator[Path]:
        yield tmp_path

    http = _client(lambda r: httpx.Response(200, json={"license": {"spdx_id": "MIT"}}))
    monkeypatch.setattr(measure_module, "repo_snapshot", snapshot)
    monkeypatch.setattr(measure_module, "build_http_client", lambda _settings: http)

    result = await measure_module.measure("owner/name@" + "a" * 40)

    assert (result.repo, result.sha, result.license) == ("owner/name", "a" * 40, "MIT")
    assert result.files == 3
    assert result.chunks >= 3
    assert result.keyword_only >= 1  # The test file is searched by words, not embedded
    assert result.embedded + result.keyword_only + result.capped == result.chunks
    assert ".py" in result.languages


async def test_main_prints_a_row_and_survives_one_failure(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    good = measure_module.Measurement("o/ok", "b" * 40, "MIT", 2, 5, 4, 1, 0, {".py": 4})

    async def fake(spec: str) -> measure_module.Measurement:
        if spec == "o/bad":
            raise RuntimeError("no such repository")
        return good

    monkeypatch.setattr(measure_module, "measure", fake)
    await measure_module.main(["o/bad", "o/ok"])
    out = capsys.readouterr().out
    assert "o/bad" in out and "failed: RuntimeError" in out
    assert "o/ok" in out and "kinds embedded" in out
