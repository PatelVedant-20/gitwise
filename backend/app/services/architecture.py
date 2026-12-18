"""The architecture overview of a repository: groups from the graph, labels from a model.

The groups and the connections are always computed from the dependency graph
(analysis/architecture.py). A model is asked only to name and describe the groups, replying
with JSON that is validated against the groups it was given. One invalid reply earns one
retry that says what was wrong; after that the plain labels are kept (`source` is
`deterministic`) and no model text is stored at all.

Like the summary, this never fails the index: a model that is missing, rate limited or
unreliable leaves a plainly labelled diagram, and a later analysis re-run tries again.
"""

import json
import logging
from datetime import datetime

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis.architecture import apply_labels, build_architecture, parse_labels
from app.models import RepoSummary
from app.schemas.architecture import Architecture
from app.services.graph_data import load_graph_inputs
from app.services.llm import LLMClient
from app.services.prompts import RepoRef, build_architecture_prompt

logger = logging.getLogger("app.architecture")


async def compute_architecture(session: AsyncSession, repo_id: int) -> Architecture:
    """Groups, connections and plain labels, from the database. Calls nothing external."""
    files, imports = await load_graph_inputs(session, repo_id)
    return build_architecture(files, imports)


async def load_stored(session: AsyncSession, repo_id: int) -> tuple[Architecture, datetime] | None:
    """The stored architecture and when it was stored, or None if absent or unreadable."""
    row = await session.get(RepoSummary, repo_id)
    if row is None or row.architecture is None:
        return None
    try:
        return Architecture.model_validate(row.architecture), row.created_at
    except ValidationError:
        logger.warning("stored architecture is unreadable", extra={"repo_id": repo_id})
        return None


async def needs_architecture(session: AsyncSession, repo_id: int) -> bool:
    """True if there is none, or only the plain version and a model could do better."""
    stored = await load_stored(session, repo_id)
    if stored is None:
        return True
    architecture, _ = stored
    return architecture.source == "deterministic" and bool(architecture.groups)


async def generate_architecture(
    session: AsyncSession,
    repo_id: int,
    repo: RepoRef,
    llm: LLMClient | None,
) -> Architecture:
    """Compute, label (with at most two model calls) and store. Returns what was stored."""
    base = await compute_architecture(session, repo_id)
    result = base
    if llm is not None and base.groups:
        labels = await _ask_model(session, repo_id, repo, base, llm)
        if labels is not None:
            result = apply_labels(base, labels)
    await _store(session, repo_id, result)
    return result


async def _ask_model(
    session: AsyncSession,
    repo_id: int,
    repo: RepoRef,
    base: Architecture,
    llm: LLMClient,
) -> dict[str, tuple[str, str]] | None:
    ids = [g.id for g in base.groups]
    groups_json = json.dumps(
        [
            {
                "id": g.id,
                "files": g.files,
                "loc": g.loc,
                "languages": g.languages,
                "key_files": g.key_files,
            }
            for g in base.groups
        ],
        separators=(",", ":"),
    )
    connections = [f"{c.source} -> {c.target} ({c.weight} imports)" for c in base.connections]
    overview = await session.scalar(
        select(RepoSummary.summary).where(RepoSummary.repo_id == repo_id)
    )

    previous: str | None = None
    problem: str | None = None
    for attempt in (1, 2):
        messages = build_architecture_prompt(
            repo=repo,
            groups_json=groups_json,
            connections=connections,
            overview=overview,
            previous_reply=previous,
            problem=problem,
        )
        try:
            completion = await llm.complete(messages, json_mode=True)
        except Exception as exc:
            # Rate limit, outage, bad key: retrying right away would not help.
            logger.warning(
                "architecture labels not written",
                extra={"repo_id": repo_id, "error": type(exc).__name__},
            )
            return None
        try:
            return parse_labels(completion.text, ids)
        except ValueError as exc:
            logger.warning(
                "architecture reply rejected",
                extra={"repo_id": repo_id, "attempt": attempt, "problem": str(exc)},
            )
            previous, problem = completion.text, str(exc)
    return None


async def _store(session: AsyncSession, repo_id: int, architecture: Architecture) -> None:
    """Set the architecture column. A row that does not exist yet is created with an empty
    overview; an existing row keeps its overview, stack and steps."""
    statement = insert(RepoSummary).values(
        repo_id=repo_id, summary="", architecture=architecture.model_dump(mode="json")
    )
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[RepoSummary.repo_id],
            set_={"architecture": statement.excluded.architecture, "created_at": func.now()},
        )
    )
    await session.commit()
