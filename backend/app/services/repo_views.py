"""What the UI reads about an indexed repository: tree, files, dependency graph, analysis.

Access follows ADR-0008, through `repos_service.get_repo`: a repository the user cannot read
is a 404, not a 403. All the data comes from the database; nothing here calls GitHub.
"""

import logging
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ValidationError
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis.file_text import InvalidPath, validate_repo_path
from app.analysis.graph_view import build_graph
from app.analysis.repo_tree import TreeFile, build_tree
from app.core.errors import AppError
from app.models import Analysis, AnalysisKind, FileNode, RepoSummary, User
from app.schemas.analysis import CommitInsights, ComplexityReport, HotspotReport, RiskReport
from app.schemas.architecture import ArchitectureOut
from app.schemas.views import (
    AnalysisOut,
    FileOut,
    GraphOut,
    RunStepOut,
    StackOut,
    SummaryOut,
    TreeOut,
)
from app.services import repos as repos_service
from app.services.analysis_run import read_run_state
from app.services.architecture import compute_architecture, load_stored
from app.services.explain import load_finding_notes
from app.services.files import read_file_text
from app.services.graph_data import load_graph_inputs

logger = logging.getLogger("app.repo_views")

MAX_EXPANDED = 50


async def get_tree(session: AsyncSession, user: User, repo_id: int) -> TreeOut:
    repo = await repos_service.get_repo(session, user, repo_id)
    rows = (
        await session.execute(
            select(
                FileNode.path, FileNode.language, FileNode.loc, FileNode.complexity, FileNode.churn
            ).where(FileNode.repo_id == repo.id)
        )
    ).all()
    files = [TreeFile(*row) for row in rows]
    return TreeOut(repo_id=repo.id, file_count=len(files), root=build_tree(files))


def invalid_path(exc: InvalidPath) -> AppError:
    return AppError("invalid_path", str(exc), 422)


async def get_file(session: AsyncSession, user: User, repo_id: int, path: str) -> FileOut:
    repo = await repos_service.get_repo(session, user, repo_id)
    try:
        path = validate_repo_path(path)
    except InvalidPath as exc:
        raise invalid_path(exc) from None
    node = await session.scalar(
        select(FileNode).where(FileNode.repo_id == repo.id, FileNode.path == path)
    )
    if node is None:
        raise AppError("not_found", "File not found.", 404)
    content, truncated = await read_file_text(session, node)
    return FileOut(
        path=node.path,
        language=node.language,
        loc=node.loc,
        content=content,
        truncated=truncated,
        complexity=node.complexity,
        churn=node.churn,
    )


async def get_graph(
    session: AsyncSession,
    user: User,
    repo_id: int,
    *,
    depth: int,
    expand: list[str],
    include_external: bool,
) -> GraphOut:
    repo = await repos_service.get_repo(session, user, repo_id)
    if len(expand) > MAX_EXPANDED:
        raise AppError("invalid_expand", f"At most {MAX_EXPANDED} folders can be expanded.", 422)
    for folder in expand:
        if folder != "(root)":
            try:
                validate_repo_path(folder)
            except InvalidPath as exc:
                raise invalid_path(exc) from None

    files, imports = await load_graph_inputs(session, repo.id)
    return build_graph(
        files, imports, depth=depth, expand=expand, include_external=include_external
    )


def _typed[T: BaseModel](model: type[T], findings: Any, repo_id: int, kind: str) -> T | None:
    """Findings stored by an older version of the code must not break the endpoint."""
    try:
        return model.model_validate(findings)
    except ValidationError:
        logger.warning(
            "stored findings do not match the schema", extra={"repo_id": repo_id, "kind": kind}
        )
        return None


async def get_analysis(
    session: AsyncSession, redis: Redis, user: User, repo_id: int
) -> AnalysisOut:
    repo = await repos_service.get_repo(session, user, repo_id)
    rows = (
        await session.execute(
            select(Analysis.kind, Analysis.findings, Analysis.created_at).where(
                Analysis.repo_id == repo.id
            )
        )
    ).all()
    stored: dict[AnalysisKind, tuple[Any, datetime]] = {k: (f, c) for k, f, c in rows}

    def load[T: BaseModel](kind: AnalysisKind, model: type[T]) -> T | None:
        found = stored.get(kind)
        return _typed(model, found[0], repo.id, kind.value) if found else None

    return AnalysisOut(
        repo_id=repo.id,
        run=await read_run_state(redis, repo.id),
        commit_insights=load(AnalysisKind.COMMIT_INSIGHTS, CommitInsights),
        complexity=load(AnalysisKind.COMPLEXITY, ComplexityReport),
        hotspots=load(AnalysisKind.HOTSPOTS, HotspotReport),
        risk=load(AnalysisKind.RISK, RiskReport),
        updated_at={kind.value: created for kind, (_, created) in stored.items()},
        notes=await load_finding_notes(session, repo),
    )


async def get_summary(session: AsyncSession, user: User, repo_id: int) -> SummaryOut:
    repo = await repos_service.get_repo(session, user, repo_id)
    row = await session.get(RepoSummary, repo.id)
    if row is None:
        return SummaryOut(repo_id=repo.id, status="missing")
    stack: StackOut | None = None
    steps: list[RunStepOut] | None = None
    try:
        stack = StackOut.model_validate(row.stack) if row.stack is not None else None
        steps = (
            [RunStepOut.model_validate(item) for item in row.run_steps]
            if row.run_steps is not None
            else None
        )
    except ValidationError:
        logger.warning("unreadable stored summary facts", extra={"repo_id": repo.id})
    return SummaryOut(
        repo_id=repo.id,
        status="ready" if row.summary else "missing",
        overview=row.summary or None,
        stack=stack,
        run_steps=steps,
        generated_at=row.created_at,
    )


async def get_architecture(session: AsyncSession, user: User, repo_id: int) -> ArchitectureOut:
    """The stored architecture, or the plain one computed now if none is stored."""
    repo = await repos_service.get_repo(session, user, repo_id)
    stored = await load_stored(session, repo.id)
    if stored is not None:
        architecture, generated_at = stored
        return ArchitectureOut(
            repo_id=repo.id, generated_at=generated_at, **architecture.model_dump()
        )
    computed = await compute_architecture(session, repo.id)
    return ArchitectureOut(repo_id=repo.id, generated_at=None, **computed.model_dump())
