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
from sqlalchemy.orm import aliased

from app.analysis.file_text import InvalidPath, clip, reconstruct_lines, validate_repo_path
from app.analysis.graph_view import GraphFile, GraphImport, build_graph
from app.analysis.repo_tree import TreeFile, build_tree
from app.core.errors import AppError
from app.models import Analysis, AnalysisKind, CodeChunk, DependencyEdge, FileNode, User
from app.schemas.analysis import CommitInsights, ComplexityReport, HotspotReport, RiskReport
from app.schemas.views import AnalysisOut, FileOut, GraphOut, TreeOut
from app.services import repos as repos_service
from app.services.analysis_run import read_run_state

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
    chunks = (
        await session.execute(
            select(CodeChunk.start_line, CodeChunk.end_line, CodeChunk.content).where(
                CodeChunk.file_id == node.id
            )
        )
    ).all()
    uncovered = [(int(number), str(text)) for number, text in (node.uncovered or [])]
    parts = [(int(start), int(end), str(content)) for start, end, content in chunks]
    lines = reconstruct_lines(parts, uncovered, node.loc)
    content, truncated = clip(lines)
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

    files = [
        GraphFile(path, language, loc, complexity)
        for path, language, loc, complexity in (
            await session.execute(
                select(FileNode.path, FileNode.language, FileNode.loc, FileNode.complexity).where(
                    FileNode.repo_id == repo.id
                )
            )
        ).all()
    ]
    source, target = aliased(FileNode), aliased(FileNode)
    imports = [
        GraphImport(from_path, to_path, package)
        for from_path, to_path, package in (
            await session.execute(
                select(source.path, target.path, DependencyEdge.external_pkg)
                .select_from(DependencyEdge)
                .join(source, source.id == DependencyEdge.source_id)
                .outerjoin(target, target.id == DependencyEdge.target_id)
                .where(source.repo_id == repo.id)
            )
        ).all()
    ]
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
    )
