"""The evaluation runner on a real database with fake providers: nothing leaves the machine."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, get_settings
from app.models import CodeChunk, Repository
from app.services.throttle import ThrottleError
from evaluation.budget import BudgetExceeded, EvalSettings, RunPaused
from evaluation.questions import Question, QuestionSet
from evaluation.repos import EvalRepo
from evaluation.runner import Runner, settings_for
from evaluation.scoring import OFF, ON, score_setting
from tests.fake_embeddings import FakeEmbeddingProvider
from tests.fake_llm import FakeCompleter, chunk, rate_limit_error
from tests.sample_repo import build_sample_repo

Factory = async_sessionmaker[AsyncSession]
MODEL = "gemini/fake-eval"
SHA = "e" * 40
REPO = EvalRepo("evalo/shop", SHA, "MIT", "Python", 1, 1, 1)
ANSWER = "The discount depends on the order total [app/service.py:L1-L5]."
STREAM = [
    chunk("The discount depends on "),
    chunk("the order total "),
    chunk("[app/service.py:L1-L5]."),
    chunk(None, usage=(200, 30)),
]


def question(qid: str, text: str, *, answerable: bool = True) -> Question:
    return Question(
        id=qid,
        tags=("single",) if answerable else ("unanswerable",),
        question=text,
        answerable=answerable,
        expected_files=("app/service.py",) if answerable else (),
        expected_symbols=(),
        facts=(),
    )


QUESTIONS = QuestionSet(
    REPO.name,
    SHA,
    "MIT",
    (
        question("q1", "How is the discount worked out for an order?"),
        question("q2", "Which JWT library signs the tokens?", answerable=False),
    ),
)


@pytest.fixture
def settings() -> Settings:
    return get_settings().model_copy(
        update={
            "llm_model": MODEL,
            "llm_fallback": "",
            "embed_model": "gemini/fake-embed",
            "embed_batch_size": 7,
        }
    )


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    return build_sample_repo(tmp_path / "checkout")


@pytest.fixture
async def clean(session_factory: Factory) -> AsyncIterator[None]:
    yield
    async with session_factory() as session:
        await session.execute(delete(Repository).where(Repository.owner == "evalo"))
        await session.commit()


def ev(tmp_path: Path, *, embed: int = 1000, gen: int = 20) -> EvalSettings:
    return EvalSettings(True, embed, gen, tmp_path / "cache")


def make_runner(
    settings: Settings,
    factory: Factory,
    checkout: Path,
    ev_settings: EvalSettings,
    *,
    embedder: FakeEmbeddingProvider | None,
    completer: Any | None,
    scorer: Any = None,
) -> Runner:
    @contextlib.asynccontextmanager
    async def snapshot(*_args: object, **_kwargs: object) -> AsyncIterator[Path]:
        yield checkout

    return Runner(
        REPO,
        QUESTIONS,
        settings,
        ev_settings,
        factory,
        inner_embedder=embedder,
        inner_completer=completer,
        snapshot=snapshot,
        scorer_loader=lambda _cfg: scorer,
    )


async def test_collect_answers_every_question_and_replays_without_a_provider(
    settings: Settings, session_factory: Factory, checkout: Path, tmp_path: Path, clean: None
) -> None:
    embedder = FakeEmbeddingProvider()
    completer = FakeCompleter({MODEL: STREAM})
    runner = make_runner(
        settings, session_factory, checkout, ev(tmp_path), embedder=embedder, completer=completer
    )

    done = await runner.collect([OFF])

    assert (done.answers, done.reused, done.failed) == (2, 0, [])
    assert len(completer.calls) == 2  # One request per question, nothing else
    assert completer.calls[0]["model"] == MODEL
    assert embedder.queries and len(embedder.documents) > 10
    stored = runner.stored_answers(OFF)
    assert set(stored) == {"q1", "q2"}
    assert "app/service.py" in stored["q1"].selected_files
    assert stored["q1"].model == MODEL and stored["q1"].tokens_in == 200
    assert stored["q1"].answer == ANSWER and stored["q1"].reranked is False

    # A second run, with no provider at all, finds everything stored and sends nothing.
    again = make_runner(
        settings, session_factory, checkout, ev(tmp_path), embedder=None, completer=None
    )
    replay = await again.collect([OFF])
    assert (replay.answers, replay.reused, replay.failed) == (0, 2, [])
    tree = again.stored_tree()
    assert tree is not None and "app/service.py" in tree
    report = score_setting(QUESTIONS, again.stored_answers(OFF), tree, OFF)
    assert report.main.count("selected_hit") == 1
    assert (report.main.citations_valid, report.main.citations_found) == (1, 1)


async def test_the_plan_counts_what_would_be_sent_and_then_nothing(
    settings: Settings, session_factory: Factory, checkout: Path, tmp_path: Path, clean: None
) -> None:
    runner = make_runner(
        settings,
        session_factory,
        checkout,
        ev(tmp_path),
        embedder=FakeEmbeddingProvider(),
        completer=FakeCompleter({MODEL: STREAM}),
    )
    before = await runner.plan([OFF, ON])
    async with session_factory() as session:
        embeddable = await session.scalar(
            select(func.count(func.distinct(CodeChunk.content))).where(
                CodeChunk.keyword_only.is_(False)
            )
        )
    assert before.embed_texts >= 2 + 1  # The chunks of the repository, and two questions
    assert before.cached_embed_texts == 0 and embeddable
    assert (before.gen_requests, before.cached_gen_requests) == (4, 0)  # 2 questions x 2 settings

    await runner.collect([OFF])
    after = await runner.plan([OFF, ON])
    assert after.embed_texts == 0 and after.cached_embed_texts > 0
    assert (after.gen_requests, after.cached_gen_requests) == (2, 2)  # Only 'on' is left


async def test_an_embedding_limit_pauses_and_the_next_run_continues_where_it_stopped(
    settings: Settings, session_factory: Factory, checkout: Path, tmp_path: Path, clean: None
) -> None:
    first = FakeEmbeddingProvider(fail_after=14, retry_after=42.0, bucket="rpm")
    runner = make_runner(
        settings, session_factory, checkout, ev(tmp_path), embedder=first, completer=None
    )
    with pytest.raises(RunPaused) as paused:
        await runner.collect([OFF])
    assert paused.value.retry_after == 42.0 and "rpm" in paused.value.reason
    assert len(first.documents) == 14  # Saved, not lost
    assert runner.meter.embed_texts == 14  # The refused batch is not counted as sent

    second = FakeEmbeddingProvider()
    resumed = make_runner(
        settings,
        session_factory,
        checkout,
        ev(tmp_path),
        embedder=second,
        completer=FakeCompleter({MODEL: STREAM}),
    )
    await resumed.collect([OFF])
    assert not set(first.documents) & set(second.documents)  # Nothing is embedded twice
    async with session_factory() as session:
        unembedded = await session.scalar(
            select(func.count()).where(
                CodeChunk.embedding.is_(None), CodeChunk.keyword_only.is_(False)
            )
        )
    assert unembedded == 0


async def test_a_model_limit_pauses_with_the_retry_time_and_stores_nothing(
    settings: Settings, session_factory: Factory, checkout: Path, tmp_path: Path, clean: None
) -> None:
    daily = FakeCompleter({MODEL: ThrottleError("gemini-chat", 5400.0, "rpd")})
    runner = make_runner(
        settings,
        session_factory,
        checkout,
        ev(tmp_path),
        embedder=FakeEmbeddingProvider(),
        completer=daily,
    )
    with pytest.raises(RunPaused) as paused:
        await runner.collect([OFF])
    assert paused.value.retry_after == 5400.0 and "rpd" in paused.value.reason
    assert runner.stored_answers(OFF) == {}
    assert runner.meter.gen_requests == 0  # A request the provider refused is not counted

    busy = FakeCompleter({MODEL: rate_limit_error(MODEL)})
    other = make_runner(
        settings,
        session_factory,
        checkout,
        ev(tmp_path),
        embedder=FakeEmbeddingProvider(),
        completer=busy,
    )
    with pytest.raises(RunPaused) as limited:
        await other.collect([OFF])
    assert limited.value.retry_after > 0 and "limit" in limited.value.reason


async def test_the_generation_budget_stops_before_a_request_over_the_limit(
    settings: Settings, session_factory: Factory, checkout: Path, tmp_path: Path, clean: None
) -> None:
    completer = FakeCompleter({MODEL: STREAM})
    runner = make_runner(
        settings,
        session_factory,
        checkout,
        ev(tmp_path, gen=1),
        embedder=FakeEmbeddingProvider(),
        completer=completer,
    )
    with pytest.raises(BudgetExceeded):
        await runner.collect([OFF])
    assert len(completer.calls) == 1
    assert set(runner.stored_answers(OFF)) == {"q1"}  # The first answer is kept


async def test_one_failed_question_is_reported_and_the_others_still_run(
    settings: Settings, session_factory: Factory, checkout: Path, tmp_path: Path, clean: None
) -> None:
    class Flaky(FakeCompleter):
        async def __call__(self, **kwargs: Any) -> Any:
            if "JWT" in str(kwargs["messages"]):
                raise ValueError("bad request")
            return await super().__call__(**kwargs)

    runner = make_runner(
        settings,
        session_factory,
        checkout,
        ev(tmp_path),
        embedder=FakeEmbeddingProvider(),
        completer=Flaky({MODEL: STREAM}),
    )
    done = await runner.collect([OFF])
    assert (
        done.answers == 1 and len(done.failed) == 1 and done.failed[0].startswith("q2 rerank-off")
    )
    assert set(runner.stored_answers(OFF)) == {"q1"}


async def test_the_reranker_setting_reorders_the_chunks_and_is_stored_apart(
    settings: Settings, session_factory: Factory, checkout: Path, tmp_path: Path, clean: None
) -> None:
    seen: list[str] = []

    def scorer(query: str, passages: list[str]) -> list[float]:
        seen.append(query)
        return [float(-i) for i in range(len(passages))][::-1]  # The worst fused one wins

    completer = FakeCompleter({MODEL: STREAM})
    runner = make_runner(
        settings,
        session_factory,
        checkout,
        ev(tmp_path),
        embedder=FakeEmbeddingProvider(),
        completer=completer,
        scorer=scorer,
    )
    await runner.collect([OFF, ON])

    off, on = runner.stored_answers(OFF), runner.stored_answers(ON)
    assert set(off) == set(on) == {"q1", "q2"}
    assert on["q1"].reranked is True and off["q1"].reranked is False
    assert off["q1"].candidate_files == on["q1"].candidate_files  # Same search, same question
    assert off["q1"].selected_files != on["q1"].selected_files  # Different chunks chosen
    assert len(seen) == 2  # The scorer ran once per question, for 'on' only
    assert runner.answer_key(QUESTIONS.questions[0], OFF) != runner.answer_key(
        QUESTIONS.questions[0], ON
    )


async def test_the_reranker_setting_refuses_to_run_without_the_model(
    settings: Settings, session_factory: Factory, checkout: Path, tmp_path: Path, clean: None
) -> None:
    embedder = FakeEmbeddingProvider()
    completer = FakeCompleter({MODEL: STREAM})
    runner = make_runner(
        settings,
        session_factory,
        checkout,
        ev(tmp_path),
        embedder=embedder,
        completer=completer,
        scorer=None,
    )
    with pytest.raises(SystemExit, match="reranker could not be loaded"):
        await runner.collect([ON])
    assert embedder.documents == [] and embedder.queries == []  # Stopped before any spend
    assert completer.calls == []


def test_settings_for_uses_one_model_and_turns_the_reranker_on_only_when_asked() -> None:
    base = get_settings().model_copy(update={"llm_fallback": "groq/x", "rerank_enabled": True})
    off, on = settings_for(base, OFF), settings_for(base, ON)
    assert off.llm_fallback == on.llm_fallback == ""
    assert off.rerank_enabled is False and off.rerank_model == ""
    assert on.rerank_enabled is True and on.rerank_model.startswith("cross-encoder/")
    assert on.rerank_timeout_seconds > base.rerank_timeout_seconds
