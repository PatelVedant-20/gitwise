"""The repository overview: facts read from manifests, prose written by the model.

Split on purpose. The stack and the run steps come from `analysis/stack.py`, which reads
manifests as text and never guesses. The model only writes a few sentences about those facts
and the README, from a small prompt (settings.summary_prompt_tokens). So a wrong framework or
a made-up command cannot come from the model, and a model outage still leaves the facts.

A failure here never fails the index. The row is stored with an empty overview, which the API
reports as `missing`, and the next analysis re-run tries again (services/analysis_run.py).
"""

import json
import logging
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis.manifests import is_manifest
from app.analysis.stack import MAX_MANIFEST_DEPTH, detect_stack, languages_by_size, manifest_depth
from app.core.config import Settings
from app.models import CodeChunk, DependencyEdge, FileNode, RepoSummary
from app.services.files import read_file_text
from app.services.llm import LLMClient
from app.services.prompts import RepoRef, TopFile, build_summary_prompt

logger = logging.getLogger("app.summary")

_README = re.compile(r"^readme(\.(md|markdown|rst|txt))?$", re.IGNORECASE)
_TEST_NAME = re.compile(r"(^test_|_test\.|\.test\.|\.spec\.|^conftest\.)", re.IGNORECASE)
_TEST_DIRS = {"test", "tests", "__tests__", "spec", "specs", "e2e", "docs", "doc", "examples"}
MAX_MANIFESTS = 20
MAX_MANIFEST_CHARS = 100_000
README_READ_CHARS = 20_000
TOP_FILES = 5
SYMBOLS_PER_FILE = 6
MAX_OVERVIEW_CHARS = 1200
MIN_OVERVIEW_CHARS = 20


@dataclass(frozen=True)
class SummaryInputs:
    readme: str | None
    manifests: dict[str, str]
    paths: list[str]
    languages: list[dict[str, Any]]
    top_files: list[TopFile]


def _is_code_candidate(path: str) -> bool:
    pure = PurePosixPath(path)
    if is_manifest(path) or _README.match(pure.name) or _TEST_NAME.search(pure.name):
        return False
    return not any(part.lower() in _TEST_DIRS for part in pure.parts[:-1])


async def gather_inputs(session: AsyncSession, repo_id: int) -> SummaryInputs:
    """Everything the summary needs, from the database (the downloaded files are long gone)."""
    nodes = (await session.scalars(select(FileNode).where(FileNode.repo_id == repo_id))).all()
    by_path = {node.path: node for node in nodes}

    readmes = sorted(
        (p for p in by_path if _README.match(PurePosixPath(p).name)),
        key=lambda p: (manifest_depth(p), p),
    )
    readme = None
    if readmes:
        readme, _ = await read_file_text(session, by_path[readmes[0]], README_READ_CHARS)

    manifest_paths = sorted(
        (p for p in by_path if is_manifest(p) and manifest_depth(p) <= MAX_MANIFEST_DEPTH),
        key=lambda p: (manifest_depth(p), p),
    )[:MAX_MANIFESTS]
    manifests = {
        p: (await read_file_text(session, by_path[p], MAX_MANIFEST_CHARS))[0]
        for p in manifest_paths
    }

    counted = await session.execute(
        select(DependencyEdge.target_id, func.count())
        .join(FileNode, FileNode.id == DependencyEdge.source_id)
        .where(FileNode.repo_id == repo_id, DependencyEdge.target_id.is_not(None))
        .group_by(DependencyEdge.target_id)
    )
    imported_by = {int(t): int(total) for t, total in counted if t is not None}
    candidates = sorted(
        (n for n in nodes if n.loc > 0 and n.language and _is_code_candidate(n.path)),
        key=lambda n: (-imported_by.get(n.id, 0), -n.loc, n.path),
    )[:TOP_FILES]
    symbols: dict[int, list[str]] = {n.id: [] for n in candidates}
    if candidates:
        rows = await session.execute(
            select(CodeChunk.file_id, CodeChunk.symbol)
            .where(CodeChunk.file_id.in_(symbols), CodeChunk.symbol.is_not(None))
            .order_by(CodeChunk.file_id, CodeChunk.start_line)
        )
        for file_id, symbol in rows:
            if (
                symbol
                and len(symbols[file_id]) < SYMBOLS_PER_FILE
                and symbol not in symbols[file_id]
            ):
                symbols[file_id].append(symbol)
    top = [TopFile(n.path, n.loc, imported_by.get(n.id, 0), symbols[n.id]) for n in candidates]
    return SummaryInputs(
        readme=readme,
        manifests=manifests,
        paths=list(by_path),
        languages=languages_by_size((n.language, n.loc) for n in nodes),
        top_files=top,
    )


def clean_overview(text: str) -> str:
    """Model output as stored prose: no code blocks, no label, one paragraph, bounded."""
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"(?m)^\s*#+\s*", "", text)  # Heading marks, not the heading text
    text = re.sub(r"[*`]+", "", text)  # Bold and inline code marks; underscores are kept
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"^(overview|summary)\s*[:\-]\s*", "", text, flags=re.IGNORECASE)
    if len(text) > MAX_OVERVIEW_CHARS:
        cut = text[:MAX_OVERVIEW_CHARS]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        text = cut[: end + 1] if end > MAX_OVERVIEW_CHARS // 2 else cut.rstrip() + "…"
    return text if len(text) >= MIN_OVERVIEW_CHARS else ""


async def generate_summary(
    session: AsyncSession,
    repo_id: int,
    repo: RepoRef,
    llm: LLMClient | None,
    settings: Settings,
) -> bool:
    """Store the facts, then try to add the overview. Returns whether an overview was written.

    Never raises for a model problem: that leaves the overview empty (reported as `missing`).
    """
    inputs = await gather_inputs(session, repo_id)
    facts = detect_stack(inputs.manifests, inputs.paths, inputs.languages)
    overview = ""
    if llm is not None:
        try:
            messages = build_summary_prompt(
                repo=repo,
                readme=inputs.readme,
                stack_json=json.dumps(facts.stack_dict(), separators=(",", ":")),
                top_files=inputs.top_files,
                max_tokens=settings.summary_prompt_tokens,
                readme_chars=settings.summary_readme_chars,
            )
            completion = await llm.complete(messages)
            overview = clean_overview(completion.text)
            if not overview:
                logger.warning("summary came back empty or unusable", extra={"repo_id": repo_id})
        except Exception as exc:
            logger.warning(
                "summary not written",
                extra={"repo_id": repo_id, "error": type(exc).__name__},
            )
    await _store(session, repo_id, overview, facts.stack_dict(), facts.steps_list())
    return bool(overview)


async def _store(
    session: AsyncSession,
    repo_id: int,
    overview: str,
    stack: dict[str, object],
    steps: list[dict[str, str]],
) -> None:
    """Insert or replace this repository's row. The architecture column is left alone."""
    statement = insert(RepoSummary).values(
        repo_id=repo_id, summary=overview, stack=stack, run_steps=steps
    )
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[RepoSummary.repo_id],
            set_={
                "summary": statement.excluded.summary,
                "stack": statement.excluded.stack,
                "run_steps": statement.excluded.run_steps,
                "created_at": func.now(),
            },
        )
    )
    await session.commit()


async def has_overview(session: AsyncSession, repo_id: int) -> bool:
    text = await session.scalar(select(RepoSummary.summary).where(RepoSummary.repo_id == repo_id))
    return bool(text)
