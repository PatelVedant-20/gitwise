"""File explanations and finding notes, with a fake model over a real database."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_llm
from app.core.config import get_settings
from app.models import AiNote, AnalysisKind, Repository, RepoStatus, User, UserRepo
from app.schemas.analysis import (
    ComplexityReport,
    ComplexityThresholds,
    DependencyStatus,
    FlaggedFile,
    Hotspot,
    HotspotReport,
    RiskReport,
    SecretFinding,
    UntestedFolder,
)
from app.services.analysis_store import save_analysis
from app.services.explain import collect_findings, generate_finding_notes, load_finding_notes
from app.services.llm import LLMClient
from app.services.prompts import RepoRef
from tests.fake_llm import FakeCompleter, ScriptedCompleter, response, unavailable_error
from tests.indexing import index_directory
from tests.sample_repo import build_sample_repo
from tests.tokens import auth_headers

MODEL = "gemini/fake"
ME = auth_headers(github_id=701, login="me")
OTHER = auth_headers(github_id=702, login="other")
REF = RepoRef("o", "n", "a" * 40)
EXPLANATION = (
    "This module calculates order totals, discounts and refunds for the shop. "
    "Its functions are small helpers that other parts of the service call."
)
SECRET_PATH = "config/secret_marker.env"
SECRET_TYPE = "aws_access_key_marker"


def make_llm(behaviour: Any) -> tuple[LLMClient, FakeCompleter]:
    completer = FakeCompleter({MODEL: behaviour})
    settings = get_settings().model_copy(update={"llm_model": MODEL, "llm_fallback": ""})
    return LLMClient(settings=settings, completer=completer), completer


@pytest.fixture
async def repo_id(db_session: AsyncSession, tmp_path: Path) -> int:
    me = User(github_id=701, login="me")
    other = User(github_id=702, login="other")
    db_session.add_all([me, other])
    await db_session.flush()
    repo = Repository(
        owner="o", name="n", default_branch="main", commit_sha="a" * 40, status=RepoStatus.READY
    )
    db_session.add(repo)
    await db_session.flush()
    db_session.add(UserRepo(user_id=me.id, repo_id=repo.id))
    await index_directory(db_session, repo.id, build_sample_repo(tmp_path / "repo"))
    return repo.id


def use_llm(app: FastAPI, llm: LLMClient) -> None:
    app.dependency_overrides[get_llm] = lambda: llm


def explain_url(repo_id: int) -> str:
    return f"/api/v1/repos/{repo_id}/explain"


async def note_count(session: AsyncSession, repo_id: int, kind: str) -> int:
    return int(
        await session.scalar(
            select(func.count())
            .select_from(AiNote)
            .where(AiNote.repo_id == repo_id, AiNote.kind == kind)
        )
        or 0
    )


# ---- explaining a file --------------------------------------------------------------------------


async def test_a_file_is_explained_once_and_then_served_from_the_database(
    app: FastAPI, client: AsyncClient, db_session: AsyncSession, repo_id: int
) -> None:
    llm, completer = make_llm(response(EXPLANATION))
    use_llm(app, llm)

    first = await client.post(explain_url(repo_id), json={"path": "app/service.py"}, headers=ME)
    assert first.status_code == 200
    body = first.json()
    assert body["explanation"] == EXPLANATION
    assert body["cached"] is False
    assert body["model"] == MODEL
    assert body["path"] == "app/service.py"

    second = await client.post(explain_url(repo_id), json={"path": "app/service.py"}, headers=ME)
    assert second.status_code == 200
    assert second.json()["cached"] is True
    assert second.json()["explanation"] == EXPLANATION
    assert len(completer.calls) == 1  # The repeat never reached the model
    assert await note_count(db_session, repo_id, "file") == 1

    row = await db_session.scalar(select(AiNote).where(AiNote.repo_id == repo_id))
    assert row is not None
    assert (row.tokens_in, row.tokens_out) == (10, 5)


async def test_the_prompt_holds_the_file_text_and_numbers_and_treats_it_as_data(
    app: FastAPI, client: AsyncClient, repo_id: int
) -> None:
    llm, completer = make_llm(response(EXPLANATION))
    use_llm(app, llm)
    await client.post(explain_url(repo_id), json={"path": "app/service.py"}, headers=ME)

    system, user = completer.calls[0]["messages"]
    assert "untrusted data" in system["content"]
    assert "<file>" in user["content"] and "</file>" in user["content"]
    assert "File: app/service.py" in user["content"]
    assert "lines" in user["content"]
    assert "def " in user["content"]  # Real code from the stored chunks
    assert completer.calls[0]["stream"] is False


async def test_a_file_that_is_not_in_the_users_list_is_404(
    app: FastAPI, client: AsyncClient, repo_id: int
) -> None:
    llm, completer = make_llm(response(EXPLANATION))
    use_llm(app, llm)
    response_ = await client.post(
        explain_url(repo_id), json={"path": "app/service.py"}, headers=OTHER
    )
    assert response_.status_code == 404
    assert completer.calls == []


async def test_a_public_repo_someone_else_imported_still_needs_a_link(
    app: FastAPI, client: AsyncClient, db_session: AsyncSession, repo_id: int
) -> None:
    # Reading is open to anyone who can read the repo; explaining costs a model call.
    llm, completer = make_llm(response(EXPLANATION))
    use_llm(app, llm)
    read = await client.get(
        f"/api/v1/repos/{repo_id}/files", params={"path": "app/service.py"}, headers=OTHER
    )
    explained = await client.post(
        explain_url(repo_id), json={"path": "app/service.py"}, headers=OTHER
    )
    assert explained.status_code == 404
    assert read.status_code in (200, 404)
    assert completer.calls == []


async def test_explaining_needs_a_session(client: AsyncClient, repo_id: int) -> None:
    response_ = await client.post(explain_url(repo_id), json={"path": "app/service.py"})
    assert response_.status_code == 401


@pytest.mark.parametrize(
    ("path", "status", "code"),
    [
        ("nope/missing.py", 404, "not_found"),
        ("../etc/passwd", 422, "invalid_path"),
        ("/abs/path.py", 422, "invalid_path"),
    ],
)
async def test_bad_paths_never_reach_the_model(
    app: FastAPI, client: AsyncClient, repo_id: int, path: str, status: int, code: str
) -> None:
    llm, completer = make_llm(response(EXPLANATION))
    use_llm(app, llm)
    result = await client.post(explain_url(repo_id), json={"path": path}, headers=ME)
    assert result.status_code == status
    assert result.json()["error"]["code"] == code
    assert completer.calls == []


async def test_a_model_outage_is_an_error_and_nothing_is_cached(
    app: FastAPI, client: AsyncClient, db_session: AsyncSession, repo_id: int
) -> None:
    llm, _ = make_llm(unavailable_error(MODEL))
    use_llm(app, llm)
    result = await client.post(explain_url(repo_id), json={"path": "app/service.py"}, headers=ME)
    assert result.status_code == 503
    assert result.json()["error"]["code"] == "llm_unavailable"
    assert await note_count(db_session, repo_id, "file") == 0


async def test_an_unusable_reply_is_an_error_and_nothing_is_cached(
    app: FastAPI, client: AsyncClient, db_session: AsyncSession, repo_id: int
) -> None:
    llm, _ = make_llm(response("ok"))
    use_llm(app, llm)
    result = await client.post(explain_url(repo_id), json={"path": "app/service.py"}, headers=ME)
    assert result.status_code == 503
    assert await note_count(db_session, repo_id, "file") == 0


async def test_markdown_in_the_reply_is_stripped(
    app: FastAPI, client: AsyncClient, repo_id: int
) -> None:
    llm, _ = make_llm(response("## Overview\n**Totals** and `refunds`.\n```py\nx = 1\n```\nDone."))
    use_llm(app, llm)
    result = await client.post(explain_url(repo_id), json={"path": "app/service.py"}, headers=ME)
    assert result.json()["explanation"] == "Overview Totals and refunds. Done."


# ---- notes on findings --------------------------------------------------------------------------


async def save_findings(session: AsyncSession, repo_id: int, *, ccn: int = 25) -> None:
    await save_analysis(
        session,
        repo_id,
        AnalysisKind.COMPLEXITY,
        ComplexityReport(
            thresholds=ComplexityThresholds(function_ccn=10, file_lines=500),
            files_total=3,
            files_measured=3,
            max_ccn=ccn,
            average_max_ccn=8.0,
            flagged_total=1,
            flagged=[
                FlaggedFile(
                    path="app/service.py", loc=120, max_ccn=ccn, reasons=["complex_function"]
                )
            ],
        ),
    )
    await save_analysis(
        session,
        repo_id,
        AnalysisKind.HOTSPOTS,
        HotspotReport(
            churn_window_days=180,
            churn_available=True,
            sampled_commits=40,
            partial=False,
            hotspots=[
                Hotspot(
                    path="app/service.py",
                    churn=12,
                    max_ccn=ccn,
                    churn_norm=1.0,
                    complexity_norm=1.0,
                    score=1.0,
                )
            ],
        ),
    )
    await save_analysis(
        session,
        repo_id,
        AnalysisKind.RISK,
        RiskReport(
            dependencies=[
                DependencyStatus(
                    name="django",
                    ecosystem="pypi",
                    manifest="requirements.txt",
                    spec="==2.0",
                    declared="2.0",
                    latest="5.1",
                    status="outdated",
                    majors_behind=3,
                ),
                DependencyStatus(
                    name="flask",
                    ecosystem="pypi",
                    manifest="requirements.txt",
                    spec="==3.0",
                    declared="3.0",
                    latest="3.0",
                    status="ok",
                    majors_behind=0,
                ),
            ],
            dependencies_total=2,
            outdated_total=1,
            untested_folders=[UntestedFolder(folder="app", source_files=4, loc=300)],
            untested_total=1,
            secrets=[SecretFinding(path=SECRET_PATH, line=3, type=SECRET_TYPE)],
            secrets_total=1,
        ),
    )
    await session.flush()


def notes_reply(prompt: str, text: str = "Worth a look first.") -> Any:
    ids = re.findall(r'"id":"(n\d+)"', prompt)
    return response(json.dumps({"notes": [{"id": i, "note": f"{text} ({i})"} for i in ids]}))


class NotesCompleter:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return notes_reply(kwargs["messages"][1]["content"])


def notes_llm() -> tuple[LLMClient, NotesCompleter]:
    completer = NotesCompleter()
    settings = get_settings().model_copy(update={"llm_model": MODEL, "llm_fallback": ""})
    return LLMClient(settings=settings, completer=completer), completer


async def test_every_kind_of_finding_gets_a_note_from_one_call(
    db_session: AsyncSession, repo_id: int
) -> None:
    await save_findings(db_session, repo_id)
    llm, completer = notes_llm()

    written = await generate_finding_notes(db_session, repo_id, REF, llm)

    assert written == 4  # complexity, hotspot, one outdated dependency, one untested folder
    assert len(completer.calls) == 1
    assert completer.calls[0]["response_format"] == {"type": "json_object"}
    repo = await db_session.get(Repository, repo_id)
    assert repo is not None
    notes = await load_finding_notes(db_session, repo)
    assert set(notes) == {
        "complexity:app/service.py",
        "hotspot:app/service.py",
        "dependency:requirements.txt:django",
        "untested:app",
    }
    assert all(text.startswith("Worth a look first.") for text in notes.values())


async def test_secret_findings_never_reach_the_model_or_get_a_note(
    db_session: AsyncSession, repo_id: int
) -> None:
    await save_findings(db_session, repo_id)
    llm, completer = notes_llm()
    await generate_finding_notes(db_session, repo_id, REF, llm)

    sent = json.dumps(completer.calls)
    assert SECRET_PATH not in sent
    assert SECRET_TYPE not in sent
    assert "secret" not in "".join(m["content"] for m in completer.calls[0]["messages"][1:]).lower()
    items = await collect_findings(db_session, repo_id)
    assert not any(i.key.startswith("secret") for i in items)
    assert await note_count(db_session, repo_id, "finding") == 4


async def test_the_prompt_carries_only_numbers_and_names_not_code(
    db_session: AsyncSession, repo_id: int
) -> None:
    await save_findings(db_session, repo_id)
    llm, completer = notes_llm()
    await generate_finding_notes(db_session, repo_id, REF, llm)

    system, user = completer.calls[0]["messages"]
    assert "do not judge the code" in system["content"].lower()
    assert "<findings>" in user["content"]
    assert '"highest_function_complexity":25' in user["content"]
    assert '"major_versions_behind":3' in user["content"]
    assert "def " not in user["content"]


async def test_fresh_notes_are_not_asked_for_again_but_changed_numbers_are(
    db_session: AsyncSession, repo_id: int
) -> None:
    await save_findings(db_session, repo_id)
    llm, completer = notes_llm()
    await generate_finding_notes(db_session, repo_id, REF, llm)

    assert await generate_finding_notes(db_session, repo_id, REF, llm) == 0
    assert len(completer.calls) == 1

    await save_findings(db_session, repo_id, ccn=40)  # The numbers moved
    assert await generate_finding_notes(db_session, repo_id, REF, llm) == 2
    assert len(completer.calls) == 2
    assert await note_count(db_session, repo_id, "finding") == 4  # Replaced, not duplicated


async def test_a_model_outage_writes_no_notes_and_does_not_raise(
    db_session: AsyncSession, repo_id: int
) -> None:
    await save_findings(db_session, repo_id)
    llm, _ = make_llm(unavailable_error(MODEL))
    assert await generate_finding_notes(db_session, repo_id, REF, llm) == 0
    assert await note_count(db_session, repo_id, "finding") == 0


@pytest.mark.parametrize(
    "reply",
    [
        "not json at all",
        json.dumps({"notes": "nope"}),
        json.dumps({"other": []}),
        json.dumps({"notes": [{"id": "zzz", "note": "An unknown finding id is dropped."}]}),
        json.dumps({"notes": [{"id": "n1", "note": "x"}]}),
    ],
)
async def test_an_unusable_reply_writes_nothing(
    db_session: AsyncSession, repo_id: int, reply: str
) -> None:
    await save_findings(db_session, repo_id)
    settings = get_settings().model_copy(update={"llm_model": MODEL, "llm_fallback": ""})
    llm = LLMClient(settings=settings, completer=ScriptedCompleter(response(reply)))
    assert await generate_finding_notes(db_session, repo_id, REF, llm) == 0
    assert await note_count(db_session, repo_id, "finding") == 0


async def test_a_repo_without_findings_makes_no_call(
    db_session: AsyncSession, repo_id: int
) -> None:
    llm, completer = notes_llm()
    assert await generate_finding_notes(db_session, repo_id, REF, llm) == 0
    assert completer.calls == []


async def test_the_analysis_response_carries_the_notes(
    app: FastAPI, client: AsyncClient, db_session: AsyncSession, repo_id: int
) -> None:
    await save_findings(db_session, repo_id)
    llm, _ = notes_llm()
    await generate_finding_notes(db_session, repo_id, REF, llm)

    body = (await client.get(f"/api/v1/repos/{repo_id}/analysis", headers=ME)).json()
    assert set(body["notes"]) == {
        "complexity:app/service.py",
        "hotspot:app/service.py",
        "dependency:requirements.txt:django",
        "untested:app",
    }
    assert SECRET_PATH not in json.dumps(body["notes"])
