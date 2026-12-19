"""Which chunks are worth embedding, and which stay keyword-search only.

Every chunk is stored, because the file viewer, explain and the analyses rebuild files from
their chunks. This only decides which of them also get a vector. A chunk without one is still
found by full-text search, which is what chat falls back to when it has no vectors.

Test files and generated or data files are never embedded. Of the rest, at most `cap` chunks
are: source first, then documentation, then examples. Inside each group, files nearer the
repository root come first, so the README beats a deeply nested page, and a file's chunks stay
together.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import IntEnum
from pathlib import PurePosixPath

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import CodeChunk

UPDATE_BATCH = 1000

TEST_DIRS = frozenset(
    {"test", "tests", "__tests__", "spec", "specs", "testdata", "fixtures", "__snapshots__",
     "__mocks__", "e2e", "cypress"}
)  # fmt: skip
GENERATED_DIRS = frozenset({"generated", "__generated__"})
DOC_DIRS = frozenset({"docs", "doc", "documentation"})
EXAMPLE_DIRS = frozenset({"examples", "example", "samples", "sample", "demo", "demos"})
DOC_SUFFIXES = frozenset({".md", ".mdx", ".rst", ".txt", ".adoc"})
# Data and picture-as-text files that say nothing a question would ask about.
DATA_SUFFIXES = frozenset({".svg", ".csv", ".tsv", ".ipynb", ".snap", ".po", ".pot"})

_TEST_NAME = re.compile(
    r"^(test_.*|conftest\.py|tests?\.\w+|.*[._-](test|tests|spec)\.\w+|.*Tests?\.(java|kt|cs|swift))$"
)
_GENERATED_NAME = re.compile(
    r"(_pb2(_grpc)?\.pyi?|\.pb\.go|\.generated\.\w+|_generated\.\w+|\.g\.dart|\.d\.ts)$"
)


class Group(IntEnum):
    """Embedding priority: a lower number is embedded first."""

    SOURCE = 0
    DOCS = 1
    EXAMPLES = 2


def is_test_path(path: str) -> bool:
    pure = PurePosixPath(path)
    return any(part in TEST_DIRS for part in pure.parts[:-1]) or bool(_TEST_NAME.match(pure.name))


def is_generated_path(path: str) -> bool:
    pure = PurePosixPath(path)
    return (
        any(part in GENERATED_DIRS for part in pure.parts[:-1])
        or pure.suffix.lower() in DATA_SUFFIXES
        or bool(_GENERATED_NAME.search(pure.name))
    )


def group_of(path: str) -> Group:
    pure = PurePosixPath(path)
    folders = pure.parts[:-1]
    if any(part in EXAMPLE_DIRS for part in folders):
        return Group.EXAMPLES
    if any(part in DOC_DIRS for part in folders) or pure.suffix.lower() in DOC_SUFFIXES:
        return Group.DOCS
    return Group.SOURCE


@dataclass(frozen=True)
class Plan:
    total: int  # every chunk of the repository
    keyword_only: tuple[int, ...]  # ids that will not be embedded
    capped: int  # how many of those were left out only because of the cap

    @property
    def embeddable(self) -> int:
        return self.total - len(self.keyword_only)


def plan_embedding(chunks: Iterable[tuple[int, str]], cap: int, *, skip_tests: bool = True) -> Plan:
    """Decide from (chunk id, file path) pairs. `cap` of 0 or less means no cap."""
    rows = list(chunks)
    keyword_only: list[int] = []
    candidates: list[tuple[tuple[int, int, str, int], int]] = []
    for chunk_id, path in rows:
        if is_generated_path(path) or (skip_tests and is_test_path(path)):
            keyword_only.append(chunk_id)
            continue
        depth = len(PurePosixPath(path).parts)
        candidates.append(((group_of(path), depth, path, chunk_id), chunk_id))
    capped = 0
    if cap > 0 and len(candidates) > cap:
        candidates.sort()
        left_out = [chunk_id for _, chunk_id in candidates[cap:]]
        capped = len(left_out)
        keyword_only.extend(left_out)
    return Plan(total=len(rows), keyword_only=tuple(sorted(keyword_only)), capped=capped)


async def apply_embedding_policy(session: AsyncSession, repo_id: int, settings: Settings) -> Plan:
    """Mark the repository's keyword-only chunks. Safe to repeat: it recomputes from scratch."""
    rows = (
        await session.execute(
            select(CodeChunk.id, CodeChunk.path).where(CodeChunk.repo_id == repo_id)
        )
    ).all()
    plan = plan_embedding(
        ((row.id, row.path) for row in rows),
        settings.embed_max_chunks,
        skip_tests=settings.embed_skip_tests,
    )
    for start in range(0, len(plan.keyword_only), UPDATE_BATCH):
        ids = plan.keyword_only[start : start + UPDATE_BATCH]
        await session.execute(
            update(CodeChunk).where(CodeChunk.id.in_(ids)).values(keyword_only=True)
        )
    return plan
