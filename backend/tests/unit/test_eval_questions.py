"""The fixed question sets keep the shape the evaluation relies on."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from evaluation.questions import QuestionSet, load_all, missing_files, missing_symbols, problems

SETS = load_all()
VALIDATORS = next(s for s in SETS if s.repo == "kvesteri/validators")


def test_three_repositories_with_ten_questions_each() -> None:
    assert sorted(s.repo for s in SETS) == [
        "kvesteri/validators",
        "sindresorhus/conf",
        "uuidjs/uuid",
    ]
    assert all(len(s.questions) == 10 for s in SETS)


@pytest.mark.parametrize("qs", SETS, ids=lambda s: s.repo)
def test_each_set_is_well_formed(qs: QuestionSet) -> None:
    assert problems(qs) == []


@pytest.mark.parametrize("qs", SETS, ids=lambda s: s.repo)
def test_each_set_covers_the_requested_kinds(qs: QuestionSet) -> None:
    tags = [t for q in qs.questions for t in q.tags]
    assert sum(not q.answerable for q in qs.questions) == 2
    assert tags.count("single") >= 2
    assert tags.count("multi") >= 2
    assert tags.count("config") == 1
    assert tags.count("test") == 1
    assert tags.count("pinned-detail") >= 3
    assert any(len(q.expected_files) >= 2 for q in qs.questions)


def test_question_ids_are_unique_across_sets() -> None:
    ids = [q.id for s in SETS for q in s.questions]
    assert len(ids) == len(set(ids))


def test_problems_catches_bad_shapes() -> None:
    from dataclasses import replace

    qs = VALIDATORS
    bad_sha = replace(qs, sha="main")
    assert any("sha" in p for p in problems(bad_sha))
    q = qs.questions[0]
    no_files = replace(qs, questions=(replace(q, expected_files=()),))
    assert any("expected files" in p for p in problems(no_files))
    unanswerable = next(x for x in qs.questions if not x.answerable)
    cited = replace(qs, questions=(replace(unanswerable, expected_files=("a.py",)),))
    assert any("nothing expected" in p for p in problems(cited))
    mislabelled = replace(qs, questions=(replace(q, answerable=False),))
    assert any("disagree" in p for p in problems(mislabelled))


def test_checkout_checks_find_missing_files_and_symbols(tmp_path: Path) -> None:
    qs = VALIDATORS
    assert len(missing_files(qs, tmp_path)) == sum(len(q.expected_files) for q in qs.questions)
    (tmp_path / "src").mkdir()
    q = next(x for x in qs.questions if x.id == "val-01")
    (tmp_path / q.expected_files[0]).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / q.expected_files[0]).write_text("def validator(): ...", encoding="utf-8")
    assert not [m for m in missing_symbols(qs, tmp_path) if m.startswith("val-01")]
    (tmp_path / q.expected_files[0]).write_text("nothing here", encoding="utf-8")
    assert any(m.startswith("val-01") for m in missing_symbols(qs, tmp_path))


@pytest.mark.skipif(
    not os.environ.get("EVAL_CHECKOUTS"),
    reason="set EVAL_CHECKOUTS to a folder holding each repo's pinned checkout, named owner__name",
)
@pytest.mark.parametrize("qs", SETS, ids=lambda s: s.repo)
def test_expected_files_and_symbols_exist_in_the_pinned_checkout(qs: QuestionSet) -> None:
    root = Path(os.environ["EVAL_CHECKOUTS"]) / qs.repo.replace("/", "__")
    assert missing_files(qs, root) == []
    assert missing_symbols(qs, root) == []
