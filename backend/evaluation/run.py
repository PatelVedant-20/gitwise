"""The evaluation, one repository at a time.

    uv run python -m evaluation.run plan    validators       # what a real run would send
    uv run python -m evaluation.run collect validators       # needs EVAL_REAL=1
    uv run python -m evaluation.run score   validators       # offline, from stored answers

`plan` and `score` call no provider. `collect` calls the real embedding and model providers,
only with EVAL_REAL=1, only within EVAL_MAX_EMBED_TEXTS and EVAL_MAX_GEN_REQUESTS, and it can
be stopped and run again: everything finished is stored and is never asked for twice.
"""

import argparse
import asyncio
import os
import sys
from datetime import UTC, datetime, timedelta

from app.core.config import Settings, get_settings
from evaluation.budget import BudgetExceeded, EvalSettings, Ledger, Plan, RunPaused
from evaluation.cache import JsonCache
from evaluation.questions import QUESTION_DIR, QuestionSet, load
from evaluation.repos import EvalRepo, by_name
from evaluation.runner import (
    DEFAULT_DATABASE_URL,
    DEFAULT_REDIS_URL,
    QUOTA_WARNING,
    RERANK_MODEL,
    Runner,
    build_maker,
    check_scratch,
    prepare_database,
    settings_for,
    stored_answers,
    stored_tree,
)
from evaluation.scoring import OFF, ON, Report, format_questions, format_report, score_setting

EXIT_FAILED = 1
EXIT_PAUSED = 2
EXIT_OVER_BUDGET = 3


def chosen_settings(rerank: str) -> list[str]:
    return {"off": [OFF], "on": [ON], "both": [OFF, ON]}[rerank]


def describe_run(
    repo: EvalRepo,
    qs: QuestionSet,
    plan: Plan,
    ev: EvalSettings,
    settings_to_run: list[str],
    llm: str,
    embed: str,
    redis_url: str,
    database_url: str,
) -> str:
    today = Ledger(ev.cache_dir).used()
    lines = [
        f"repository:   {repo.name} at {repo.sha}",
        f"questions:    {len(qs.questions)} x settings {', '.join(settings_to_run)}",
        f"models:       answers {llm}; embeddings {embed}"
        + (f"; reranker {RERANK_MODEL} (local)" if ON in settings_to_run else ""),
        f"scratch db:   {database_url.rsplit('/', 1)[-1]}",
        f"redis db:     {redis_url.rsplit('/', 1)[-1]} (its own; 0, 14 and 15 are refused)",
        f"cache:        {ev.cache_dir}",
        f"sent today:   {today['embed_texts']} embedding texts, {today['gen_requests']} model "
        "requests (by this tool, UTC day)",
        "",
        plan.describe(ev),
        "(model requests are an upper bound: two settings that build the identical prompt",
        " share one answer)",
        "",
        QUOTA_WARNING,
    ]
    return "\n".join(lines)


def report_for(
    repo: EvalRepo, qs: QuestionSet, settings_to_run: list[str]
) -> tuple[list[Report], str | None]:
    settings = get_settings()
    ev = EvalSettings.from_env()
    tree = stored_tree(JsonCache(ev.cache_dir, "trees"), repo)
    if tree is None:
        return [], "No saved copy of the checkout. Run `plan` or `collect` first."
    cache = JsonCache(ev.cache_dir, "answers")
    reports = [
        score_setting(qs, stored_answers(cache, repo, qs, settings_for(settings, s), s), tree, s)
        for s in settings_to_run
    ]
    return reports, None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="evaluation.run", description=__doc__)
    parser.add_argument("command", choices=["plan", "collect", "score"])
    parser.add_argument("repo", help="owner/name or just the name, e.g. validators")
    parser.add_argument("--rerank", choices=["off", "on", "both"], default="both")
    parser.add_argument("--out", help="also write the score report to this file")
    args = parser.parse_args(argv)

    repo = by_name(args.repo)
    qs = load(QUESTION_DIR / repo.question_file)
    to_run = chosen_settings(args.rerank)

    if args.command == "score":
        reports, problem = report_for(repo, qs, to_run)
        if problem:
            print(problem, file=sys.stderr)
            return EXIT_FAILED
        text = format_report(reports) + "\n\n" + format_questions(reports)
        print(text)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as handle:
                handle.write(text + "\n")
        return 0

    settings = get_settings()
    ev = EvalSettings.from_env()
    database_url = os.environ.get("EVAL_DATABASE_URL", DEFAULT_DATABASE_URL)
    redis_url = os.environ.get("EVAL_REDIS_URL", DEFAULT_REDIS_URL)
    check_scratch(database_url, redis_url)
    real = args.command == "collect"
    if real:
        ev.require_real()
        if not settings.gemini_api_key.get_secret_value():
            raise SystemExit("GEMINI_API_KEY is not set (the evaluation reads it like the app).")
    prepare_database(database_url)
    return asyncio.run(run(args.command, repo, qs, to_run, settings, ev, database_url, redis_url))


async def run(
    command: str,
    repo: EvalRepo,
    qs: QuestionSet,
    to_run: list[str],
    settings: Settings,
    ev: EvalSettings,
    database_url: str,
    redis_url: str,
) -> int:
    import litellm
    from redis.asyncio import Redis

    from app.services.embeddings import build_embedder
    from app.services.throttle import Throttle, limits_from_settings

    real = command == "collect"
    redis = Redis.from_url(redis_url) if real else None
    throttle = Throttle(redis, limits_from_settings(settings)) if redis is not None else None
    runner = Runner(
        repo,
        qs,
        settings,
        ev,
        build_maker(database_url),
        inner_embedder=build_embedder(settings, throttle) if real else None,
        inner_completer=litellm.acompletion if real else None,
        throttle=throttle,
    )
    try:
        plan = await runner.plan(to_run)
        print(
            describe_run(
                repo,
                qs,
                plan,
                ev,
                to_run,
                settings.llm_model,
                settings.embed_model,
                redis_url,
                database_url,
            )
        )
        if command == "plan":
            try:
                plan.check(ev)
                print("\nWithin the limits above.")
            except BudgetExceeded as error:
                print(f"\nOver the limits: {error}")
            return 0
        plan.check(ev)  # Nothing is sent if the run would pass a limit
        print("\nstarting; this prints progress as each question finishes.\n", flush=True)
        done = await runner.collect(to_run, progress=lambda line: print(line, flush=True))
    except BudgetExceeded as error:
        print(f"\nStopped: {error}", file=sys.stderr)
        return EXIT_OVER_BUDGET
    except RunPaused as pause:
        resume = datetime.now(UTC) + timedelta(seconds=pause.retry_after)
        print(
            f"\nPaused: {pause.reason}. Everything finished is stored.\n"
            f"Run the same command again after {resume:%Y-%m-%d %H:%M} UTC "
            f"(in about {max(1, round(pause.retry_after / 60))} minutes).",
            file=sys.stderr,
        )
        return EXIT_PAUSED
    finally:
        if redis is not None:
            await redis.aclose()
    print(
        f"finished: {done.answers} new answers, {done.reused} already stored, "
        f"{len(done.failed)} failed"
    )
    for failure in done.failed:
        print(f"  failed: {failure}", file=sys.stderr)
    return EXIT_FAILED if done.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
