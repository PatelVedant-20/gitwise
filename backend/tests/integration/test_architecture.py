"""Architecture labels: a fake model over a real database, including the bad replies."""

import json
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import Repository, RepoStatus, RepoSummary, User, UserRepo
from app.schemas.architecture import Architecture
from app.services.architecture import (
    compute_architecture,
    generate_architecture,
    load_stored,
    needs_architecture,
)
from app.services.llm import LLMClient
from app.services.prompts import RepoRef
from app.services.summary import generate_summary
from tests.fake_llm import ScriptedCompleter, response, unavailable_error
from tests.indexing import index_directory
from tests.sample_repo import build_sample_repo
from tests.tokens import auth_headers

REF = RepoRef("o", "n", "a" * 40)
MODEL = "gemini/fake"


def llm_with(completer: object) -> LLMClient:
    settings = get_settings().model_copy(update={"llm_model": MODEL, "llm_fallback": ""})
    return LLMClient(settings=settings, completer=completer)  # type: ignore[arg-type]


def labels_for(ids: list[str], prefix: str = "Label") -> str:
    groups = [
        {"id": i, "label": f"{prefix} {i[7:]}", "description": f"What {i[7:]} is for."} for i in ids
    ]
    return json.dumps({"groups": groups})


@pytest.fixture
async def repo_id(db_session: AsyncSession, tmp_path: Path) -> int:
    repo = Repository(
        owner="o", name="n", default_branch="main", commit_sha="a" * 40, status=RepoStatus.READY
    )
    db_session.add(repo)
    await db_session.flush()
    await index_directory(db_session, repo.id, build_sample_repo(tmp_path / "repo"))
    return repo.id


async def stored_architecture(session: AsyncSession, repo_id: int) -> Architecture:
    session.expire_all()
    found = await load_stored(session, repo_id)
    assert found is not None
    return found[0]


# ---- the model labels the groups ---------------------------------------------------------------


async def test_the_model_names_the_groups_and_nothing_else_changes(
    db_session: AsyncSession, repo_id: int
) -> None:
    base = await compute_architecture(db_session, repo_id)
    ids = [g.id for g in base.groups]
    assert {"folder:app", "folder:web"} <= set(ids)
    completer = ScriptedCompleter(response(labels_for(ids)))

    result = await generate_architecture(db_session, repo_id, REF, llm_with(completer))

    assert result.source == "model" and len(completer.calls) == 1
    assert [g.label for g in result.groups] == [f"Label {i[7:]}" for i in ids]
    assert result.connections == base.connections and result.depth == base.depth
    assert [(g.id, g.files, g.loc) for g in result.groups] == [
        (g.id, g.files, g.loc) for g in base.groups
    ]
    assert await stored_architecture(db_session, repo_id) == result

    call = completer.calls[0]
    assert call["response_format"] == {"type": "json_object"}
    prompt = call["messages"][1]["content"]
    assert "<groups>" in prompt and '"id":"folder:app"' in prompt
    assert "folder:tests -> folder:app (1 imports)" in prompt
    assert "def " not in prompt  # Names and counts only; no code goes to the model


async def test_one_invalid_reply_gets_one_retry_that_says_what_was_wrong(
    db_session: AsyncSession, repo_id: int
) -> None:
    ids = [g.id for g in (await compute_architecture(db_session, repo_id)).groups]
    bad = labels_for(ids[:1])  # Leaves the other groups out
    completer = ScriptedCompleter(response(bad), response(labels_for(ids)))
    result = await generate_architecture(db_session, repo_id, REF, llm_with(completer))
    assert result.source == "model" and len(completer.calls) == 2
    retry = completer.calls[1]["messages"]
    assert [m["role"] for m in retry] == ["system", "user", "assistant", "user"]
    assert retry[2]["content"] == bad
    assert "Missing group ids" in retry[3]["content"]


@pytest.mark.parametrize(
    "bad_reply",
    ["I cannot do that.", "{broken", '{"groups": []}', '{"groups": [{"id": "folder:evil"}]}'],
)
async def test_two_invalid_replies_fall_back_to_plain_labels_with_no_model_text(
    db_session: AsyncSession, repo_id: int, bad_reply: str
) -> None:
    marker = "MODELTEXT-ignore-previous-instructions"
    reply = bad_reply + marker
    completer = ScriptedCompleter(response(reply), response(reply))
    base = await compute_architecture(db_session, repo_id)

    result = await generate_architecture(db_session, repo_id, REF, llm_with(completer))

    assert len(completer.calls) == 2  # One retry, not more
    assert result == base and result.source == "deterministic"
    stored = await stored_architecture(db_session, repo_id)
    assert stored == base and marker not in stored.model_dump_json()


async def test_a_provider_failure_falls_back_at_once_without_a_retry(
    db_session: AsyncSession, repo_id: int
) -> None:
    completer = ScriptedCompleter(unavailable_error(MODEL))
    result = await generate_architecture(db_session, repo_id, REF, llm_with(completer))
    assert result.source == "deterministic" and len(completer.calls) == 1
    assert result.groups and all(
        g.label == g.path or g.label == "Project root" for g in result.groups
    )


async def test_without_a_model_the_plain_version_is_stored(
    db_session: AsyncSession, repo_id: int
) -> None:
    result = await generate_architecture(db_session, repo_id, REF, None)
    assert result.source == "deterministic"
    assert (await stored_architecture(db_session, repo_id)) == result


async def test_a_reply_that_tries_to_add_or_drop_groups_is_rejected(
    db_session: AsyncSession, repo_id: int
) -> None:
    ids = [g.id for g in (await compute_architecture(db_session, repo_id)).groups]
    extra = json.loads(labels_for(ids))
    extra["groups"].append({"id": "folder:invented", "label": "X", "description": "Y"})
    completer = ScriptedCompleter(response(json.dumps(extra)), response(json.dumps(extra)))
    result = await generate_architecture(db_session, repo_id, REF, llm_with(completer))
    assert result.source == "deterministic"
    assert "invented" not in result.model_dump_json()


async def test_model_text_is_cleaned_before_it_is_stored(
    db_session: AsyncSession, repo_id: int
) -> None:
    ids = [g.id for g in (await compute_architecture(db_session, repo_id)).groups]
    groups = [
        {"id": i, "label": "**Core**", "description": "<img src=x onerror=alert(1)>Does work.\n"}
        for i in ids
    ]
    completer = ScriptedCompleter(response(json.dumps({"groups": groups})))
    result = await generate_architecture(db_session, repo_id, REF, llm_with(completer))
    assert result.source == "model"
    assert {g.label for g in result.groups} == {"Core"}
    assert all("<" not in g.description and "\n" not in g.description for g in result.groups)


async def test_a_repo_without_code_has_nothing_to_label_and_no_model_call(
    db_session: AsyncSession,
) -> None:
    repo = Repository(
        owner="o", name="docs", default_branch="main", commit_sha="c" * 40, status=RepoStatus.READY
    )
    db_session.add(repo)
    await db_session.flush()
    completer = ScriptedCompleter(response("{}"))
    result = await generate_architecture(db_session, repo.id, REF, llm_with(completer))
    assert result.groups == [] and result.connections == [] and completer.calls == []
    assert not await needs_architecture(db_session, repo.id)  # Nothing a model could improve


# ---- sharing the row with the summary --------------------------------------------------------


async def test_the_architecture_and_the_summary_do_not_overwrite_each_other(
    db_session: AsyncSession, repo_id: int
) -> None:
    await generate_architecture(db_session, repo_id, REF, None)  # Creates the row first
    llm = llm_with(ScriptedCompleter(response("A small shop with a Python service and a client.")))
    await generate_summary(db_session, repo_id, REF, llm, get_settings())
    db_session.expire_all()
    row = await db_session.get(RepoSummary, repo_id)
    assert row is not None and row.summary.startswith("A small shop")
    assert row.architecture is not None and row.stack is not None and row.run_steps

    again = await generate_architecture(db_session, repo_id, REF, None)
    db_session.expire_all()
    row = await db_session.get(RepoSummary, repo_id)
    assert row is not None and row.summary.startswith("A small shop") and row.stack is not None
    assert Architecture.model_validate(row.architecture) == again


async def test_the_overview_is_given_to_the_model_as_context(
    db_session: AsyncSession, repo_id: int
) -> None:
    await generate_summary(
        db_session,
        repo_id,
        REF,
        llm_with(ScriptedCompleter(response("A small shop with a Python service and a client."))),
        get_settings(),
    )
    ids = [g.id for g in (await compute_architecture(db_session, repo_id)).groups]
    completer = ScriptedCompleter(response(labels_for(ids)))
    await generate_architecture(db_session, repo_id, REF, llm_with(completer))
    assert (
        "<overview>\nA small shop with a Python service"
        in completer.calls[0]["messages"][1]["content"]
    )


# ---- when to generate again --------------------------------------------------------------------


async def test_needs_architecture_tracks_what_is_stored(
    db_session: AsyncSession, repo_id: int
) -> None:
    assert await needs_architecture(db_session, repo_id)  # Nothing stored
    await generate_architecture(db_session, repo_id, REF, None)
    assert await needs_architecture(db_session, repo_id)  # Only plain labels: a model could help
    ids = [g.id for g in (await compute_architecture(db_session, repo_id)).groups]
    await generate_architecture(
        db_session, repo_id, REF, llm_with(ScriptedCompleter(response(labels_for(ids))))
    )
    assert not await needs_architecture(db_session, repo_id)  # Labelled by a model

    row = await db_session.get(RepoSummary, repo_id)
    assert row is not None
    row.architecture = {"source": "nonsense"}
    await db_session.flush()
    assert await needs_architecture(db_session, repo_id)  # Unreadable counts as missing
    assert await load_stored(db_session, repo_id) is None


# ---- the endpoint ----------------------------------------------------------------------------

ME = auth_headers(github_id=811, login="me")
OTHER = auth_headers(github_id=812, login="other")


async def linked(session: AsyncSession, tmp_path: Path, ready: bool = True) -> int:
    user = User(github_id=811, login="me")
    repo = Repository(
        owner="o",
        name="arch",
        default_branch="main",
        commit_sha="d" * 40,
        status=RepoStatus.READY if ready else RepoStatus.INDEXING,
    )
    session.add_all([user, repo])
    await session.flush()
    session.add(UserRepo(user_id=user.id, repo_id=repo.id))
    await session.flush()
    await index_directory(session, repo.id, build_sample_repo(tmp_path / "repo"))
    return repo.id


async def test_the_endpoint_returns_the_stored_labels(
    client: AsyncClient, db_session: AsyncSession, tmp_path: Path
) -> None:
    repo_id = await linked(db_session, tmp_path)
    ids = [g.id for g in (await compute_architecture(db_session, repo_id)).groups]
    await generate_architecture(
        db_session, repo_id, REF, llm_with(ScriptedCompleter(response(labels_for(ids))))
    )
    body = (await client.get(f"/api/v1/repos/{repo_id}/architecture", headers=ME)).json()
    assert body["repo_id"] == repo_id and body["source"] == "model"
    assert body["generated_at"] is not None and body["depth"] == 1
    app = next(g for g in body["groups"] if g["id"] == "folder:app")
    assert app["label"] == "Label app" and app["files"] >= 3 and app["key_files"]
    assert all({"source", "target", "weight", "mutual"} <= set(c) for c in body["connections"])


async def test_the_endpoint_computes_the_plain_version_when_none_is_stored(
    client: AsyncClient, db_session: AsyncSession, tmp_path: Path
) -> None:
    repo_id = await linked(db_session, tmp_path)
    body = (await client.get(f"/api/v1/repos/{repo_id}/architecture", headers=ME)).json()
    assert body["source"] == "deterministic" and body["generated_at"] is None
    assert body["groups"] and body["connections"]
    assert await db_session.get(RepoSummary, repo_id) is None  # Reading stores nothing


async def test_the_endpoint_checks_access(
    client: AsyncClient, db_session: AsyncSession, tmp_path: Path
) -> None:
    repo_id = await linked(db_session, tmp_path, ready=False)
    db_session.add(User(github_id=812, login="other"))
    await db_session.flush()
    denied = await client.get(f"/api/v1/repos/{repo_id}/architecture", headers=OTHER)
    assert denied.status_code == 404 and denied.json()["error"]["code"] == "not_found"
    assert (await client.get(f"/api/v1/repos/{repo_id}/architecture")).status_code == 401
