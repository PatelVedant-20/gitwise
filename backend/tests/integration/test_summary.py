"""The repository overview: facts from manifests, prose from a fake model, over a real DB."""

from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import Repository, RepoStatus, RepoSummary, User, UserRepo
from app.services.llm import LLMClient
from app.services.prompts import RepoRef
from app.services.summary import clean_overview, generate_summary, has_overview
from tests.fake_llm import FakeCompleter, response, unavailable_error
from tests.indexing import index_directory
from tests.sample_repo import build_sample_repo
from tests.tokens import auth_headers

MODEL = "gemini/fake"
OVERVIEW = (
    "Sample shop is a small demonstration project with a Python order-processing service and "
    "a TypeScript web client. The service calculates discounts and refunds, and the web side "
    "formats prices and fetches data from an API."
)
REF = RepoRef("o", "n", "a" * 40)


def llm_returning(behaviour: object) -> tuple[LLMClient, FakeCompleter]:
    completer = FakeCompleter({MODEL: behaviour})
    settings = get_settings().model_copy(update={"llm_model": MODEL, "llm_fallback": ""})
    return LLMClient(settings=settings, completer=completer), completer


@pytest.fixture
async def repo_id(db_session: AsyncSession, tmp_path: Path) -> int:
    repo = Repository(
        owner="o", name="n", default_branch="main", commit_sha="a" * 40, status=RepoStatus.READY
    )
    db_session.add(repo)
    await db_session.flush()
    await index_directory(db_session, repo.id, build_sample_repo(tmp_path / "repo"))
    return repo.id


async def row_of(session: AsyncSession, repo_id: int) -> RepoSummary:
    session.expire_all()
    row = await session.get(RepoSummary, repo_id)
    assert row is not None
    return row


# ---- generating ---------------------------------------------------------------------------------


async def test_the_overview_is_written_from_the_readme_and_the_facts(
    db_session: AsyncSession, repo_id: int
) -> None:
    llm, completer = llm_returning(response(OVERVIEW))
    assert await generate_summary(db_session, repo_id, REF, llm, get_settings()) is True

    row = await row_of(db_session, repo_id)
    assert row.summary == OVERVIEW
    assert [f["name"] for f in row.stack["frameworks"]] == ["React", "Express", "Django", "Flask"]  # type: ignore[index]
    assert [s["command"] for s in row.run_steps] == [  # type: ignore[union-attr]
        "npm install",
        "pip install .",
        "pip install -r requirements.txt",
    ]
    assert row.stack["languages"][0]["name"] == "python"  # type: ignore[index]
    assert await has_overview(db_session, repo_id)

    (call,) = completer.calls
    assert call["stream"] is False
    system, user = call["messages"]
    assert system["role"] == "system" and user["role"] == "user"
    prompt = user["content"]
    assert "Sample shop" in prompt  # The README
    assert '"React"' in prompt or "React" in prompt  # The stack facts
    files = prompt.split("<files>\n")[1].split("\n</files>")[0]
    assert "app/service.py" in files or "app/utils.py" in files
    assert "tests/test_service.py" not in files and "README.md" not in files
    assert "package.json" not in files
    total = sum(len(m["content"]) for m in call["messages"]) / 4
    assert total <= get_settings().summary_prompt_tokens


async def test_the_model_only_writes_prose_never_the_facts(
    db_session: AsyncSession, repo_id: int
) -> None:
    lie = "It is a Rust project. Run it with `cargo run --release` after installing Elixir."
    llm, _ = llm_returning(response(lie))
    await generate_summary(db_session, repo_id, REF, llm, get_settings())
    row = await row_of(db_session, repo_id)
    assert "Rust" in row.summary  # Prose is stored as written...
    assert "Rust" not in str(row.stack) and "cargo" not in str(row.run_steps)  # ...facts are not


async def test_a_model_failure_keeps_the_facts_and_marks_the_overview_missing(
    db_session: AsyncSession, repo_id: int
) -> None:
    llm, completer = llm_returning(unavailable_error(MODEL))
    assert await generate_summary(db_session, repo_id, REF, llm, get_settings()) is False
    row = await row_of(db_session, repo_id)
    assert row.summary == "" and row.stack["frameworks"] and row.run_steps  # type: ignore[index]
    assert not await has_overview(db_session, repo_id)
    assert len(completer.calls) == 1


async def test_without_a_model_only_the_facts_are_stored(
    db_session: AsyncSession, repo_id: int
) -> None:
    assert await generate_summary(db_session, repo_id, REF, None, get_settings()) is False
    row = await row_of(db_session, repo_id)
    assert row.summary == "" and row.run_steps


@pytest.mark.parametrize("output", ["", "   ", "ok", "```python\nprint(1)\n```"])
async def test_an_unusable_answer_counts_as_missing(
    db_session: AsyncSession, repo_id: int, output: str
) -> None:
    llm, _ = llm_returning(response(output))
    assert await generate_summary(db_session, repo_id, REF, llm, get_settings()) is False
    assert (await row_of(db_session, repo_id)).summary == ""


async def test_regenerating_replaces_the_row_and_keeps_the_architecture(
    db_session: AsyncSession, repo_id: int
) -> None:
    await generate_summary(db_session, repo_id, REF, None, get_settings())
    (await row_of(db_session, repo_id)).architecture = {"groups": ["kept"]}
    await db_session.flush()

    llm, _ = llm_returning(response(OVERVIEW))
    await generate_summary(db_session, repo_id, REF, llm, get_settings())
    count = await db_session.scalar(
        select(func.count()).select_from(RepoSummary).where(RepoSummary.repo_id == repo_id)
    )
    row = await row_of(db_session, repo_id)
    assert count == 1 and row.summary == OVERVIEW and row.architecture == {"groups": ["kept"]}


async def test_a_repo_without_a_readme_or_manifests_still_works(db_session: AsyncSession) -> None:
    repo = Repository(
        owner="o", name="bare", default_branch="main", commit_sha="b" * 40, status=RepoStatus.READY
    )
    db_session.add(repo)
    await db_session.flush()
    llm, completer = llm_returning(response(OVERVIEW))
    assert await generate_summary(db_session, repo.id, REF, llm, get_settings()) is True
    assert "README: none provided." in completer.calls[0]["messages"][1]["content"]
    row = await row_of(db_session, repo.id)
    assert row.run_steps == [] and row.stack["frameworks"] == []  # type: ignore[index]


# ---- cleaning the model's text ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Overview: A small shop app for demos.", "A small shop app for demos."),
        ("**Summary** - A small shop app for demos.", "A small shop app for demos."),
        ("It runs `process_order` in order_service.", "It runs process_order in order_service."),
        ("# Shop\n\nA small shop\napp with two parts.", "Shop A small shop app with two parts."),
        (
            "Before.\n```sh\nrm -rf /\n```\nAfter, a longer sentence here.",
            "Before. After, a longer sentence here.",
        ),
        ("  Spaced   out   words in a sentence.  ", "Spaced out words in a sentence."),
        ("short", ""),
        ("", ""),
    ],
)
def test_clean_overview(raw: str, expected: str) -> None:
    assert clean_overview(raw) == expected


def test_a_very_long_overview_is_cut_at_a_sentence() -> None:
    cleaned = clean_overview("This is a sentence about the code. " * 100)
    assert len(cleaned) <= 1200 and cleaned.endswith(".")


# ---- the endpoint -------------------------------------------------------------------------------

ME = auth_headers(github_id=801, login="me")
OTHER = auth_headers(github_id=802, login="other")


async def linked_repo(session: AsyncSession, github_id: int, ready: bool = True) -> int:
    user = User(github_id=github_id, login=f"u{github_id}")
    session.add(user)
    await session.flush()
    repo = Repository(
        owner="o",
        name=f"r{github_id}",
        default_branch="main",
        commit_sha=f"{github_id:040d}",
        status=RepoStatus.READY if ready else RepoStatus.INDEXING,
    )
    session.add(repo)
    await session.flush()
    session.add(UserRepo(user_id=user.id, repo_id=repo.id))
    await session.flush()
    return repo.id


async def test_get_summary_returns_the_stored_facts_and_overview(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    repo_id = await linked_repo(db_session, 801)
    db_session.add(
        RepoSummary(
            repo_id=repo_id,
            summary=OVERVIEW,
            stack={
                "languages": [{"name": "python", "loc": 90, "share": 0.9}],
                "frameworks": [{"name": "Flask", "version": "1.1.2", "source": "requirements.txt"}],
                "tools": [],
                "manifests": ["requirements.txt"],
            },
            run_steps=[
                {
                    "label": "Install",
                    "command": "pip install -r requirements.txt",
                    "source": "requirements.txt",
                }
            ],
        )
    )
    await db_session.flush()
    response_ = await client.get(f"/api/v1/repos/{repo_id}/summary", headers=ME)
    assert response_.status_code == 200
    body = response_.json()
    assert body["status"] == "ready" and body["overview"] == OVERVIEW
    assert body["stack"]["frameworks"][0] == {
        "name": "Flask",
        "version": "1.1.2",
        "source": "requirements.txt",
    }
    assert body["run_steps"][0]["command"] == "pip install -r requirements.txt"
    assert body["generated_at"] is not None


async def test_get_summary_is_missing_with_facts_when_only_the_overview_failed(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    repo_id = await linked_repo(db_session, 801)
    db_session.add(
        RepoSummary(
            repo_id=repo_id,
            summary="",
            stack={"languages": [], "frameworks": [], "tools": [], "manifests": []},
            run_steps=[],
        )
    )
    await db_session.flush()
    body = (await client.get(f"/api/v1/repos/{repo_id}/summary", headers=ME)).json()
    assert body["status"] == "missing" and body["overview"] is None
    assert body["stack"]["frameworks"] == [] and body["run_steps"] == []


async def test_get_summary_for_a_repo_with_no_row_is_missing(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    repo_id = await linked_repo(db_session, 801)
    body = (await client.get(f"/api/v1/repos/{repo_id}/summary", headers=ME)).json()
    assert body == {
        "repo_id": repo_id,
        "status": "missing",
        "overview": None,
        "stack": None,
        "run_steps": None,
        "generated_at": None,
    }


async def test_someone_elses_private_repo_summary_is_404_and_a_bad_token_is_401(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    repo_id = await linked_repo(db_session, 801, ready=False)  # Not ready: not public either
    db_session.add(User(github_id=802, login="other"))
    await db_session.flush()
    response_ = await client.get(f"/api/v1/repos/{repo_id}/summary", headers=OTHER)
    assert response_.status_code == 404
    assert response_.json()["error"]["code"] == "not_found"
    assert (await client.get(f"/api/v1/repos/{repo_id}/summary")).status_code == 401
