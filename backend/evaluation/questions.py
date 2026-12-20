"""The fixed question sets, one file per evaluation repository.

The files in `evaluation/questions/` are committed before the first real run and are not
edited after it. A change to one would make the recorded numbers incomparable, so a new
question set is a new file, not an edit.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

QUESTION_DIR = Path(__file__).parent / "questions"

KINDS = {"single", "multi", "config", "test", "unanswerable"}
TAGS = KINDS | {"pinned-detail"}


@dataclass(frozen=True)
class Question:
    id: str
    tags: tuple[str, ...]
    question: str
    answerable: bool
    expected_files: tuple[str, ...]
    expected_symbols: tuple[str, ...]
    facts: tuple[str, ...]


@dataclass(frozen=True)
class QuestionSet:
    repo: str
    sha: str
    licence: str
    questions: tuple[Question, ...]


def load(path: Path) -> QuestionSet:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return QuestionSet(
        repo=raw["repo"],
        sha=raw["sha"],
        licence=raw["licence"],
        questions=tuple(
            Question(
                id=q["id"],
                tags=tuple(q["tags"]),
                question=q["question"],
                answerable=q["answerable"],
                expected_files=tuple(q["expected_files"]),
                expected_symbols=tuple(q["expected_symbols"]),
                facts=tuple(q["facts"]),
            )
            for q in raw["questions"]
        ),
    )


def load_all() -> list[QuestionSet]:
    return [load(p) for p in sorted(QUESTION_DIR.glob("*.json"))]


def problems(qs: QuestionSet) -> list[str]:
    """What is wrong with the shape of a question set (nothing, if it is sound)."""
    found: list[str] = []
    if len(qs.sha) != 40 or any(c not in "0123456789abcdef" for c in qs.sha):
        found.append(f"{qs.repo}: sha is not a full commit hash")
    ids = [q.id for q in qs.questions]
    if len(set(ids)) != len(ids):
        found.append(f"{qs.repo}: duplicate question ids")
    for q in qs.questions:
        unknown = set(q.tags) - TAGS
        if unknown:
            found.append(f"{q.id}: unknown tags {sorted(unknown)}")
        if q.answerable == ("unanswerable" in q.tags):
            found.append(f"{q.id}: answerable and the 'unanswerable' tag disagree")
        if q.answerable and not q.expected_files:
            found.append(f"{q.id}: an answerable question needs expected files")
        if not q.answerable and (q.expected_files or q.expected_symbols or q.facts):
            found.append(f"{q.id}: an unanswerable question has nothing expected")
        if not q.question.strip():
            found.append(f"{q.id}: empty question")
    return found


def missing_files(qs: QuestionSet, checkout: Path) -> list[str]:
    """Expected files that do not exist in the pinned checkout."""
    return [
        f"{q.id}: {name}"
        for q in qs.questions
        for name in q.expected_files
        if not (checkout / name).is_file()
    ]


def missing_symbols(qs: QuestionSet, checkout: Path) -> list[str]:
    """Expected symbols that appear in none of the question's expected files."""
    found: list[str] = []
    for q in qs.questions:
        text = "\n".join(
            (checkout / name).read_text(encoding="utf-8", errors="replace")
            for name in q.expected_files
            if (checkout / name).is_file()
        )
        found.extend(f"{q.id}: {sym}" for sym in q.expected_symbols if sym not in text)
    return found
