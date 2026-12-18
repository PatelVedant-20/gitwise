"""Loading a repository's files and imports for the graph and architecture views."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.analysis.graph_view import GraphFile, GraphImport
from app.models import DependencyEdge, FileNode


async def load_graph_inputs(
    session: AsyncSession, repo_id: int
) -> tuple[list[GraphFile], list[GraphImport]]:
    files = [
        GraphFile(path, language, loc, complexity)
        for path, language, loc, complexity in (
            await session.execute(
                select(FileNode.path, FileNode.language, FileNode.loc, FileNode.complexity).where(
                    FileNode.repo_id == repo_id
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
                .where(source.repo_id == repo_id)
            )
        ).all()
    ]
    return files, imports
