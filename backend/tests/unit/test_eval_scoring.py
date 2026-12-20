"""Scoring stored answers: retrieval hit, citation validity and refusal, with no provider."""

from __future__ import annotations

from pathlib import Path

import pytest

from evaluation.checkout import as_shown, read_tree
from evaluation.questions import Question, QuestionSet
from evaluation.scoring import (
    OFF,
    ON,
    Answer,
    format_questions,
    format_report,
    says_not_found,
    score_question,
    score_setting,
)

FILES = {"src/a.py": 40, "src/b.py": 10, "tests/test_a.py": 20}


def question(
    qid: str,
    *,
    tags: tuple[str, ...] = ("single",),
    answerable: bool = True,
    files: tuple[str, ...] = ("src/a.py",),
    facts: tuple[str, ...] = (),
) -> Question:
    return Question(
        id=qid,
        tags=tags,
        question=f"question {qid}?",
        answerable=answerable,
        expected_files=files if answerable else (),
        expected_symbols=(),
        facts=facts if answerable else (),
    )


def answer(
    qid: str,
    text: str,
    *,
    selected: tuple[str, ...] = ("src/a.py",),
    candidates: tuple[str, ...] | None = None,
    setting: str = OFF,
    reranked: bool = False,
) -> Answer:
    return Answer(
        question_id=qid,
        setting=setting,
        answer=text,
        model="m",
        tokens_in=1,
        tokens_out=1,
        selected_files=list(selected),
        candidate_files=list(candidates if candidates is not None else selected),
        prompt_files=list(selected),
        reranked=reranked,
    )


# ---- the checkout --------------------------------------------------------------------------


def test_read_tree_counts_lines_and_skips_binary_and_git(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("one\ntwo\nthree\n", encoding="utf-8")
    (tmp_path / "blob.bin").write_bytes(b"\xff\xfe\x00\x01")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("x\n", encoding="utf-8")
    (tmp_path / "empty.txt").write_text("", encoding="utf-8")

    assert read_tree(tmp_path) == {"empty.txt": 0, "src/a.py": 3}
    assert [(c.path, c.end_line) for c in as_shown(read_tree(tmp_path))] == [("src/a.py", 3)]


# ---- citation validity -----------------------------------------------------------------------


def test_a_citation_is_real_only_if_the_file_and_the_lines_exist() -> None:
    q = question("q1")
    text = (
        "It is set here [src/a.py:L10-L12]. Also [src/b.py:L1-L10]. "
        "Wrong lines [src/b.py:L5-L99]. No such file [src/zzz.py:L1-L2]. "
        "Another [src/a.py:L40-L40]."
    )
    score = score_question(q, answer("q1", text), FILES)
    assert (score.citations_found, score.citations_valid) == (5, 3)
    assert score.cites_expected is True


def test_citing_only_another_file_is_not_citing_the_expected_one() -> None:
    score = score_question(question("q1"), answer("q1", "See [src/b.py:L1-L3]."), FILES)
    assert score.citations_valid == 1
    assert score.cites_expected is False


def test_an_answer_without_citations_has_none_found() -> None:
    score = score_question(question("q1"), answer("q1", "It does something."), FILES)
    assert (score.citations_found, score.citations_valid, score.cites_expected) == (0, 0, False)


def test_brackets_that_are_not_citations_are_left_alone() -> None:
    score = score_question(question("q1"), answer("q1", "items[0:5] and [1] and [x]"), FILES)
    assert score.citations_found == 0


# ---- retrieval --------------------------------------------------------------------------------


def test_retrieval_hit_is_measured_on_chosen_chunks_search_results_and_the_prompt() -> None:
    q = question("q1", files=("src/a.py", "src/b.py"))
    found_late = answer("q1", "x", selected=("src/b.py",), candidates=("src/b.py", "src/a.py"))
    score = score_question(q, found_late, FILES)
    assert score.selected_hit and score.candidate_hit and score.prompt_hit
    assert score.all_expected_selected is False
    missed = score_question(q, answer("q1", "x", selected=("src/c.py",)), FILES)
    assert not (missed.selected_hit or missed.candidate_hit or missed.prompt_hit)
    both = score_question(q, answer("q1", "x", selected=("src/a.py", "src/b.py")), FILES)
    assert both.all_expected_selected


def test_a_question_without_a_stored_answer_scores_nothing() -> None:
    score = score_question(question("q1"), None, FILES)
    assert score.answer is None and not score.selected_hit


# ---- refusal ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "The excerpts do not contain a JWT validator. Look in src/validators.",
        "I cannot find any async API in the provided code.",
        "There is no mention of ULIDs in the excerpts.",
        "That function is not present in the shown code.",
        "The library doesn't provide an ORM adapter.",
        "Gzip support isn't part of the excerpts.",
    ],
)
def test_phrases_that_say_it_is_not_there(text: str) -> None:
    assert says_not_found(text)


@pytest.mark.parametrize(
    "text",
    [
        "The validator checks the signature with HMAC [src/a.py:L1-L5].",
        "Use between() with min_val and max_val.",
        "",
    ],
)
def test_ordinary_answers_are_not_refusals(text: str) -> None:
    assert not says_not_found(text)


def test_a_refusal_with_an_invented_citation_is_not_clean() -> None:
    q = question("u1", tags=("unanswerable",), answerable=False)
    qs = QuestionSet("o/n", "a" * 40, "MIT", (q,))
    clean = score_setting(qs, {"u1": answer("u1", "The excerpts do not contain it.")}, FILES, OFF)
    assert (clean.refusals.refused, clean.refusals.invented, clean.refusals.clean) == (1, 0, 1)
    invented = answer("u1", "It is not in the excerpts, but see [src/zzz.py:L1-L9].")
    report = score_setting(qs, {"u1": invented}, FILES, OFF)
    assert (report.refusals.refused, report.refusals.invented, report.refusals.clean) == (1, 1, 0)
    assert report.refusals.cited_anything == 1
    confident = score_setting(
        qs, {"u1": answer("u1", "It uses HS256 [src/a.py:L1-L2].")}, FILES, OFF
    )
    assert (confident.refusals.refused, confident.refusals.clean) == (0, 0)


# ---- the report -----------------------------------------------------------------------------


def make_set() -> QuestionSet:
    return QuestionSet(
        "o/n",
        "b" * 40,
        "MIT",
        (
            question("q1", facts=("alpha", "beta")),
            question("q2", files=("src/b.py",)),
            question("t1", tags=("test",), files=("tests/test_a.py",)),
            question("u1", tags=("unanswerable",), answerable=False),
        ),
    )


def test_test_file_questions_are_reported_apart_from_the_headline() -> None:
    qs = make_set()
    answers = {
        "q1": answer("q1", "Alpha is here [src/a.py:L1-L2]."),
        "q2": answer("q2", "Not cited.", selected=("src/a.py",)),
        "t1": answer("t1", "Tests [tests/test_a.py:L1-L4].", selected=("src/a.py",)),
        "u1": answer("u1", "The excerpts do not contain it."),
    }
    report = score_setting(qs, answers, FILES, OFF)
    assert (report.main.n, report.tests.n, report.refusals.n) == (2, 1, 1)
    assert report.main.count("selected_hit") == 1  # q1 hit, q2 missed
    assert report.tests.count("selected_hit") == 0
    assert (report.main.citations_valid, report.main.citations_found) == (1, 1)
    assert report.answered == 4


def test_missing_answers_are_counted_out_of_the_questions_asked() -> None:
    qs = make_set()
    report = score_setting(qs, {"q1": answer("q1", "x")}, FILES, OFF)
    assert (report.answered, report.total) == (1, 4)
    assert len(report.main.answered) == 1 and report.main.n == 2


def test_the_text_report_gives_counts_with_sizes_and_both_settings() -> None:
    qs = make_set()
    off = {
        "q1": answer("q1", "Alpha [src/a.py:L1-L2]."),
        "q2": answer("q2", "x", selected=("src/b.py",)),
    }
    on = {
        "q1": answer("q1", "Alpha beta [src/a.py:L1-L2].", setting=ON, reranked=True),
        "q2": answer("q2", "x", selected=("src/a.py",), setting=ON, reranked=True),
    }
    reports = [score_setting(qs, off, FILES, OFF), score_setting(qs, on, FILES, ON)]
    text = format_report(reports)
    assert "rerank-off" in text and "rerank-on" in text
    assert "2 answerable (not test) + 1 about a test file + 1 unanswerable" in text
    assert "sample this small" in text
    assert "2/2" in text and "1/2" in text  # Hits: 2 of 2 off, 1 of 2 on
    detail = format_questions(reports)
    assert "q1 [single] chosen hit" in detail and "t1: no stored answer" in detail
    assert "facts 2/2" in detail  # Alpha and beta are both in the reranked answer
