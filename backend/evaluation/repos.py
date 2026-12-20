"""The repositories the evaluation runs on, pinned to a commit.

Each is public, permissively licensed (the licence file at the pinned commit was read, not
only the label GitHub shows) and small enough to embed within the free quota. `chunks` and
`embedded` were measured with `evaluation.measure` under the ADR-0017 embedding policy
(cap 900, tests skipped), so the pre-run plan can be checked against them.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EvalRepo:
    name: str  # owner/name
    sha: str
    licence: str
    languages: str
    files: int
    chunks: int
    embedded: int  # Texts sent for embedding at the default policy

    @property
    def owner(self) -> str:
        return self.name.split("/", 1)[0]

    @property
    def short(self) -> str:
        return self.name.split("/", 1)[1]

    @property
    def question_file(self) -> str:
        return f"{self.short}.json"


REPOS: tuple[EvalRepo, ...] = (
    EvalRepo(
        name="kvesteri/validators",
        sha="22786cc6e7283a0fa452c179797e447f798db9f0",
        licence="MIT",
        languages="Python",
        files=131,
        chunks=489,
        embedded=258,
    ),
    EvalRepo(
        name="uuidjs/uuid",
        sha="4337511b5539394296d45d1ce3e07daa51ce968a",
        licence="MIT",
        languages="TypeScript, JavaScript",
        files=133,
        chunks=272,
        embedded=212,
    ),
    EvalRepo(
        name="sindresorhus/conf",
        sha="4b4895551419a7aa162048b45a70cc605cc789df",
        licence="MIT",
        languages="TypeScript",
        files=36,
        chunks=968,
        embedded=167,
    ),
)


def by_name(name: str) -> EvalRepo:
    for repo in REPOS:
        if repo.name == name or repo.short == name:
            return repo
    raise KeyError(f"{name!r} is not an evaluation repository")
