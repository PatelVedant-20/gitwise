"""Runs the analyses for a repository again, and tracks whether a run is in progress.

A run recomputes everything that does not need the repository's files: commit insights,
hotspots, the complexity report and the dependency check (see ADR-0011), and writes the
repository overview and architecture labels if they are missing. Each step is
independent, so a GitHub outage still leaves the other three refreshed.

Two Redis keys per repository. `analysis:lock` is set with NX while a run is queued or
running, which is what stops two runs; it expires on its own if a worker dies. `analysis:run`
holds the state of the latest run for the UI and outlives the lock, so a finished run never
blocks the next one.
"""

import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis.registry import RegistryClient
from app.core.config import Settings
from app.core.errors import AppError
from app.models import Repository, RepoStatus, User
from app.schemas.views import RunState
from app.services import repos as repos_service
from app.services.architecture import generate_architecture, needs_architecture
from app.services.complexity import run_complexity_report
from app.services.explain import generate_finding_notes
from app.services.github import GitHubClient
from app.services.history import run_commit_insights
from app.services.hotspots import run_hotspots
from app.services.llm import LLMClient
from app.services.prompts import RepoRef
from app.services.risk import refresh_risk_report
from app.services.summary import generate_summary, has_overview
from app.workers.queue import EnqueueAnalysis

logger = logging.getLogger("app.analysis_run")

# A run that has not finished by then is assumed dead and the lock is released.
RUNNING_TTL_SECONDS = 900
FINISHED_TTL_SECONDS = 24 * 3600


def _key(repo_id: int) -> str:
    return f"analysis:run:{repo_id}"


def _lock(repo_id: int) -> str:
    return f"analysis:lock:{repo_id}"


async def read_run_state(redis: Redis, repo_id: int) -> RunState | None:
    raw = await redis.get(_key(repo_id))
    if raw is None:
        return None
    try:
        return RunState.model_validate_json(raw)
    except ValueError:
        logger.warning("unreadable run state", extra={"repo_id": repo_id})
        return None


async def begin_run(redis: Redis, repo_id: int) -> RunState | None:
    """Take the run lock and mark the run as running. None if a run is already going."""
    if not await redis.set(_lock(repo_id), "1", nx=True, ex=RUNNING_TTL_SECONDS):
        return None
    state = RunState(state="running", started_at=datetime.now(UTC))
    await redis.set(_key(repo_id), state.model_dump_json(), ex=RUNNING_TTL_SECONDS)
    return state


async def end_run(
    redis: Redis, repo_id: int, state: RunState, outcome: str, error_code: str | None
) -> RunState:
    """Record how the run ended and release the lock."""
    finished = state.model_copy(
        update={
            "state": outcome,
            "finished_at": datetime.now(UTC),
            "error_code": error_code,
        }
    )
    await redis.set(_key(repo_id), finished.model_dump_json(), ex=FINISHED_TTL_SECONDS)
    await redis.delete(_lock(repo_id))
    return finished


async def _abandon(redis: Redis, repo_id: int) -> None:
    """Undo `begin_run` when nothing was queued."""
    await redis.delete(_lock(repo_id), _key(repo_id))


async def schedule_analysis(redis: Redis, enqueue: EnqueueAnalysis, repo_id: int) -> bool:
    """Queue a run unless one is already going. Returns whether one was queued."""
    state = await begin_run(redis, repo_id)
    if state is None:
        return False
    try:
        await enqueue(repo_id)
    except Exception:
        await _abandon(redis, repo_id)  # Nothing is running, so nothing may stay locked
        raise
    return True


async def request_rerun(
    session: AsyncSession,
    redis: Redis,
    enqueue: EnqueueAnalysis,
    user: User,
    repo_id: int,
) -> RunState:
    """The API side of `POST /repos/{id}/analysis`."""
    repo = await repos_service.get_linked_repo(session, user, repo_id)
    if repo.status != RepoStatus.READY:
        raise AppError("repo_not_ready", "The repository is not indexed yet.", 409)
    state = await begin_run(redis, repo_id)
    if state is None:
        raise AppError("analysis_in_progress", "An analysis is already running.", 409)
    try:
        await enqueue(repo_id)
    except Exception:
        await _abandon(redis, repo_id)
        logger.error("could not queue analysis", extra={"repo_id": repo_id}, exc_info=True)
        raise AppError(
            "queue_unavailable", "Could not queue the analysis. Please try again.", 503
        ) from None
    return state


def _code(exc: BaseException) -> str:
    return exc.code if isinstance(exc, AppError) else "analysis_failed"


async def run_analysis(
    session: AsyncSession,
    redis: Redis,
    github: GitHubClient,
    registry: RegistryClient,
    repo_id: int,
    settings: Settings,
    now: datetime | None = None,
    llm: LLMClient | None = None,
) -> RunState:
    """Recompute every analysis that does not need the files. Never raises."""
    state = await begin_run(redis, repo_id) or RunState(
        state="running", started_at=datetime.now(UTC)
    )
    # A scheduled run already holds the lock; make the state say "running" from now.
    await redis.set(_key(repo_id), state.model_dump_json(), ex=RUNNING_TTL_SECONDS)

    repo = await session.get(Repository, repo_id)
    if repo is None:  # Deleted since it was queued (for example pruned)
        return await end_run(redis, repo_id, state, "failed", "not_found")

    async def history() -> None:
        await run_commit_insights(session, github, repo, settings, now)
        await session.commit()

    async def summary() -> None:
        # Only fills a gap: a summary that exists is not rewritten (it costs model quota).
        if llm is not None and not await has_overview(session, repo_id):
            ref = RepoRef(repo.owner, repo.name, repo.commit_sha)
            await generate_summary(session, repo_id, ref, llm, settings)

    async def architecture() -> None:
        # Only fills a gap, or replaces plain labels when a model is available to do better.
        if llm is not None and await needs_architecture(session, repo_id):
            ref = RepoRef(repo.owner, repo.name, repo.commit_sha)
            await generate_architecture(session, repo_id, ref, llm)

    async def notes() -> None:
        # One model call for the findings that have no fresh note. Never fails the run.
        if llm is not None:
            ref = RepoRef(repo.owner, repo.name, repo.commit_sha)
            await generate_finding_notes(session, repo_id, ref, llm)

    steps: dict[str, Callable[[], Awaitable[object]]] = {
        "commit_insights": history,
        "hotspots": lambda: run_hotspots(session, repo_id),
        "complexity": lambda: run_complexity_report(session, repo_id),
        "risk": lambda: refresh_risk_report(session, repo_id, registry),
        "summary": summary,
        "architecture": architecture,
        "notes": notes,
    }
    errors: list[str] = []
    for name, step in steps.items():
        try:
            await step()
        except Exception as exc:
            await session.rollback()
            errors.append(_code(exc))
            logger.warning(
                "analysis step failed", extra={"repo_id": repo_id, "step": name}, exc_info=True
            )

    outcome = "done" if not errors else "failed" if len(errors) == len(steps) else "partial"
    return await end_run(redis, repo_id, state, outcome, errors[0] if errors else None)
