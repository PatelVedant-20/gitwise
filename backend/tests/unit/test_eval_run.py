"""The guards and the command line of the evaluation. No database, Redis or provider."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.config import get_settings
from evaluation.budget import EvalSettings, Plan
from evaluation.cache import JsonCache
from evaluation.questions import QUESTION_DIR, load
from evaluation.repos import by_name
from evaluation.run import chosen_settings, describe_run, main
from evaluation.runner import (
    DEFAULT_DATABASE_URL,
    DEFAULT_REDIS_URL,
    QUOTA_WARNING,
    answer_key,
    check_scratch,
    settings_for,
    tree_key,
)
from evaluation.scoring import OFF, ON, Answer

DB = "postgresql+asyncpg://u:p@localhost:5433/gitwise_eval"


def test_the_defaults_are_a_scratch_database_and_redis_13() -> None:
    check_scratch(DEFAULT_DATABASE_URL, DEFAULT_REDIS_URL)
    assert DEFAULT_REDIS_URL.endswith("/13")


@pytest.mark.parametrize(
    "redis", ["redis://localhost:6379/0", "redis://localhost:6379", "redis://h:6379/"]
)
def test_redis_database_zero_is_refused_however_it_is_written(redis: str) -> None:
    with pytest.raises(SystemExit, match="Refusing Redis database 0"):
        check_scratch(DB, redis)


@pytest.mark.parametrize("db", [14, 15])
def test_the_timing_and_test_databases_are_refused_too(db: int) -> None:
    with pytest.raises(SystemExit, match=f"Refusing Redis database {db}"):
        check_scratch(DB, f"redis://localhost:6379/{db}")


@pytest.mark.parametrize("name", ["gitwise", "gitwise_test", "gitwise_timing", "evaluation"])
def test_only_a_database_named_for_the_evaluation_is_accepted(name: str) -> None:
    url = f"postgresql+asyncpg://u:p@localhost:5433/{name}"
    with pytest.raises(SystemExit, match="ends in '_eval'"):
        check_scratch(url, DEFAULT_REDIS_URL)


def test_chosen_settings() -> None:
    assert chosen_settings("off") == [OFF]
    assert chosen_settings("on") == [ON]
    assert chosen_settings("both") == [OFF, ON]


def test_the_plan_printout_shows_the_numbers_the_limits_and_the_quota_warning(
    tmp_path: Path,
) -> None:
    repo = by_name("validators")
    qs = load(QUESTION_DIR / repo.question_file)
    ev = EvalSettings(True, 300, 20, tmp_path)
    plan = Plan(embed_texts=268, cached_embed_texts=0, gen_requests=20, cached_gen_requests=0)
    text = describe_run(
        repo,
        qs,
        plan,
        ev,
        [OFF, ON],
        "gemini/m",
        "gemini/e",
        DEFAULT_REDIS_URL,
        DEFAULT_DATABASE_URL,
    )
    assert repo.sha in text and "10 x settings rerank-off, rerank-on" in text
    assert "embedding texts to send: 268" in text and "limit 300" in text
    assert "generation requests to send: 20" in text and "limit 20" in text
    assert "redis db:     13" in text and "0, 14 and 15 are refused" in text
    assert "gitwise_eval" in text and "reranker" in text
    assert QUOTA_WARNING in text
    assert "account-wide" in text and "paused import jobs" in text
    only_off = describe_run(
        repo, qs, plan, ev, [OFF], "gemini/m", "gemini/e", DEFAULT_REDIS_URL, DEFAULT_DATABASE_URL
    )
    assert "reranker" not in only_off


def test_an_answer_is_stored_per_setting_and_per_model() -> None:
    repo = by_name("validators")
    qs = load(QUESTION_DIR / repo.question_file)
    q = qs.questions[0]
    base = get_settings()
    off = answer_key(repo, settings_for(base, OFF), q, OFF)
    assert off != answer_key(repo, settings_for(base, ON), q, ON)
    other = base.model_copy(update={"llm_model": "gemini/another"})
    assert off != answer_key(repo, settings_for(other, OFF), q, OFF)
    assert off == answer_key(repo, settings_for(base, OFF), q, OFF)
    assert tree_key(repo) != tree_key(by_name("uuid"))


def test_score_needs_a_saved_checkout_and_then_works_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("EVAL_CACHE_DIR", str(tmp_path))
    assert main(["score", "validators"]) == 1
    assert "Run `plan` or `collect` first" in capsys.readouterr().err

    repo = by_name("validators")
    qs = load(QUESTION_DIR / repo.question_file)
    JsonCache(tmp_path, "trees").put(
        tree_key(repo), {"src/validators/utils.py": 99, "src/validators/length.py": 45}
    )
    base = get_settings()
    q = qs.questions[0]  # val-01
    answers = JsonCache(tmp_path, "answers")
    for setting in (OFF, ON):
        stored = Answer(
            q.id,
            setting,
            "Set RAISE_VALIDATION_ERROR to True [src/validators/utils.py:L50-L60].",
            "m",
            10,
            5,
            ["src/validators/utils.py"],
            ["src/validators/utils.py"],
            ["src/validators/utils.py"],
            setting == ON,
        )
        answers.put(answer_key(repo, settings_for(base, setting), q, setting), stored.to_json())

    out_file = tmp_path / "report.txt"
    assert main(["score", "validators", "--out", str(out_file)]) == 0
    printed = capsys.readouterr().out
    assert "kvesteri/validators at 22786cc6e728" in printed
    assert "rerank-off" in printed and "rerank-on" in printed
    assert "1/10" in printed  # One answer stored out of ten questions
    assert "val-01 [single, pinned-detail] chosen hit" in printed
    assert "val-02: no stored answer" in printed
    assert out_file.read_text(encoding="utf-8").startswith("kvesteri/validators")


def test_collect_is_off_unless_the_opt_in_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVAL_REAL", raising=False)
    monkeypatch.setenv("EVAL_DATABASE_URL", DB)
    monkeypatch.setenv("EVAL_REDIS_URL", DEFAULT_REDIS_URL)
    with pytest.raises(SystemExit, match="EVAL_REAL=1"):
        main(["collect", "validators"])


def test_collect_refuses_the_apps_redis_before_anything_else(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EVAL_REAL", "1")
    monkeypatch.setenv("EVAL_DATABASE_URL", DB)
    monkeypatch.setenv("EVAL_REDIS_URL", "redis://localhost:6379/0")
    with pytest.raises(SystemExit, match="Refusing Redis database 0"):
        main(["collect", "validators"])
