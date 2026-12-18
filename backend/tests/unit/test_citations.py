"""services/citations.py: which citations survive, and how the text is rewritten."""

import logging

import pytest

from app.services.citations import process_citations
from app.services.prompts import IncludedChunk

SHOWN = [
    IncludedChunk(1, "app/service.py", 10, 40),
    IncludedChunk(2, "app/utils.py", 1, 20),
    IncludedChunk(3, "web/api.ts", 5, 15),
]


def run(answer: str, shown: list[IncludedChunk] | None = None):  # type: ignore[no-untyped-def]
    return process_citations(answer, SHOWN if shown is None else shown)


def pairs(result) -> list[tuple[str, int, int]]:  # type: ignore[no-untyped-def]
    return [(c.path, c.start_line, c.end_line) for c in result.citations]


# ---- valid --------------------


def test_a_citation_inside_a_shown_range_is_kept() -> None:
    result = run("It discounts large orders [app/service.py:L12-L30].")
    assert pairs(result) == [("app/service.py", 12, 30)]
    assert result.text == "It discounts large orders [app/service.py:L12-L30]."
    assert (result.found, result.dropped) == (1, 0)


def test_the_whole_shown_range_and_its_edges_are_valid() -> None:
    result = run("[app/service.py:L10-L40] [app/service.py:L10-L10] [app/service.py:L40-L40]")
    assert pairs(result) == [
        ("app/service.py", 10, 40),
        ("app/service.py", 10, 10),
        ("app/service.py", 40, 40),
    ]


def test_several_valid_citations_keep_the_order_of_first_appearance() -> None:
    result = run("A [web/api.ts:L6-L8] B [app/utils.py:L1-L2] C [app/service.py:L11-L12]")
    assert [c.path for c in result.citations] == ["web/api.ts", "app/utils.py", "app/service.py"]


def test_a_repeated_citation_is_listed_once_but_counted_each_time() -> None:
    result = run("[app/utils.py:L1-L5] and again [app/utils.py:L1-L5]")
    assert pairs(result) == [("app/utils.py", 1, 5)] and result.found == 2


# ---- tolerated forms --------------------


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("[app/service.py:L12]", (12, 12)),
        ("[app/service.py:L12-30]", (12, 30)),
        ("[app/service.py:L12-L30]", (12, 30)),
        ("[app/service.py:L12–L30]", (12, 30)),  # en dash
        ("[ app/service.py : L12 - L30 ]", (12, 30)),
        ("[app/service.py:l12-l30]".replace("l", "L"), (12, 30)),
        ("[app/service.py:12-30]", (12, 30)),  # No L at all (seen from a real model)
        ("[app/service.py:12]", (12, 12)),
        ("[app/service.py: 12 - 30]", (12, 30)),
        ("[./app/service.py:L12-L30]", (12, 30)),
        ("[`app/service.py`:L12-L30]", (12, 30)),
    ],
)
def test_the_forms_a_model_writes_are_accepted_and_normalised(
    written: str, expected: tuple[int, int]
) -> None:
    result = run(f"See {written}.")
    assert pairs(result) == [("app/service.py", *expected)]
    assert result.text == f"See [app/service.py:L{expected[0]}-L{expected[1]}]."


def test_several_citations_in_one_bracket_are_split_and_checked_one_by_one() -> None:
    result = run("Both [app/service.py:L12-L20, app/utils.py:L3; nope.py:L1-L2] do it.")
    assert pairs(result) == [("app/service.py", 12, 20), ("app/utils.py", 3, 3)]
    assert result.text == "Both [app/service.py:L12-L20] [app/utils.py:L3-L3] do it."
    assert (result.found, result.dropped) == (3, 1)


# ---- not valid --------------------


@pytest.mark.parametrize(
    "citation",
    [
        "[app/service.py:L5-L12]",  # Starts before what was shown
        "[app/service.py:L30-L50]",  # Ends after it
        "[app/service.py:L100-L120]",  # Entirely outside
        "[app/service.py:L41]",  # One line past the end
        "[app/service.py:L9]",  # One line before the start
    ],
)
def test_a_range_outside_what_was_shown_is_dropped(citation: str) -> None:
    result = run(f"Claim {citation}.")
    assert result.citations == [] and result.text == "Claim." and result.dropped == 1


@pytest.mark.parametrize(
    "citation",
    [
        "[nope.py:L1-L5]",  # A file that was never shown
        "[app/other.py:L12-L20]",
        "[App/Service.py:L12-L20]",  # Paths are case sensitive
        "[service.py:L12-L20]",  # Only part of the path
        "[app/service.py/x:L12-L20]",
        "[web/api.ts:L1-L4]",  # Right file, lines not shown
    ],
)
def test_a_path_that_was_not_shown_is_dropped(citation: str) -> None:
    result = run(f"Claim {citation}.")
    assert result.citations == [] and result.text == "Claim." and result.dropped == 1


@pytest.mark.parametrize(
    "citation",
    [
        "[app/service.py:L12-]",  # No end
        "[app/service.py:L12-L]",
        "[app/service.py:L30-L12]",  # Reversed
        "[app/service.py:L0-L5]",  # Lines start at 1
        "[app/service.py:L0]",
        "[:L12-L20]",  # No path
        "[ :L12 ]",
        "[app/service.py:L12-L20-L25]",
        "[app/service.py:L12 to L20]",
    ],
)
def test_a_malformed_citation_is_dropped_not_guessed_at(citation: str) -> None:
    result = run(f"Claim {citation}.")
    assert result.citations == [] and result.text == "Claim." and result.dropped == 1


def test_huge_line_numbers_do_not_break_anything() -> None:
    result = run("[app/service.py:L1-L99999999999999999999] [app/service.py:L99999999999]")
    assert result.citations == [] and result.dropped == 2


# ---- chunks that touch or overlap --------------------


def test_a_range_across_two_chunks_that_touch_is_valid() -> None:
    shown = [IncludedChunk(1, "a.py", 1, 40), IncludedChunk(2, "a.py", 41, 90)]
    result = run("[a.py:L30-L60]", shown)
    assert pairs(result) == [("a.py", 30, 60)] and result.dropped == 0


def test_a_range_across_overlapping_chunks_is_valid() -> None:
    shown = [IncludedChunk(1, "a.py", 1, 50), IncludedChunk(2, "a.py", 40, 90)]
    assert pairs(run("[a.py:L45-L80]", shown)) == [("a.py", 45, 80)]


def test_the_order_chunks_were_given_in_does_not_matter() -> None:
    shown = [IncludedChunk(2, "a.py", 41, 90), IncludedChunk(1, "a.py", 1, 40)]
    assert pairs(run("[a.py:L30-L60]", shown)) == [("a.py", 30, 60)]


def test_a_range_across_a_gap_between_chunks_is_dropped() -> None:
    shown = [IncludedChunk(1, "a.py", 1, 40), IncludedChunk(2, "a.py", 42, 90)]  # Line 41 unseen
    result = run("[a.py:L30-L60] [a.py:L41-L41] [a.py:L30-L40] [a.py:L42-L60]", shown)
    assert pairs(result) == [("a.py", 30, 40), ("a.py", 42, 60)] and result.dropped == 2


def test_chunks_of_different_files_are_never_joined() -> None:
    shown = [IncludedChunk(1, "a.py", 1, 40), IncludedChunk(2, "b.py", 41, 90)]
    assert run("[a.py:L30-L60] [b.py:L30-L60]", shown).citations == []


def test_a_chunk_that_was_cut_only_vouches_for_the_lines_that_were_shown() -> None:
    cut = [IncludedChunk(1, "a.py", 1, 60, truncated=True)]  # The chunk really ended at line 200
    assert pairs(run("[a.py:L10-L60] [a.py:L10-L61]", cut)) == [("a.py", 10, 60)]


def test_a_path_the_prompt_sanitised_is_matched_and_reported_with_its_real_name() -> None:
    shown = [IncludedChunk(1, "odd\nname.py", 1, 10)]  # The header showed odd_name.py
    result = run("[odd_name.py:L2-L3]", shown)
    assert pairs(result) == [("odd\nname.py", 2, 3)]


# ---- text rewriting --------------------


def test_an_answer_with_no_citations_is_returned_unchanged() -> None:
    answer = "No code was relevant.\n\n- Look in `app/` first.\n"
    result = run(answer)
    assert (result.text, result.citations, result.found, result.dropped) == (answer, [], 0, 0)


def test_an_empty_answer_and_empty_shown_list() -> None:
    assert run("").text == "" and run("", []).citations == []
    result = run("Claim [app/service.py:L12-L20].", [])  # Nothing was shown, so nothing is valid
    assert result.citations == [] and result.text == "Claim."


def test_a_citation_without_an_l_is_checked_like_any_other() -> None:
    result = run("Ok [app/service.py:12-18], bad [app/service.py:100-120], gone [nope.py:1-2].")
    assert pairs(result) == [("app/service.py", 12, 18)]
    assert result.text == "Ok [app/service.py:L12-L18], bad, gone." and result.dropped == 2


@pytest.mark.parametrize(
    "text",
    [
        "Use items[0:5] or data[10:20] here.",
        "At [10:30] and [9:05].",
        "A [a:1] and [x:y:2] and [1.5:2].",
        "The [section 3: 4 steps] note and [Note: 3 items].",
        "Dict[str, int] and arr[i:j].",
    ],
)
def test_slices_times_and_notes_are_not_mistaken_for_citations(text: str) -> None:
    result = run(text)
    assert result.text == text and result.found == 0


def test_a_dropped_citation_leaves_no_stray_spaces_or_punctuation_gaps() -> None:
    cases = {
        "It works [x.py:L1-L2]. Next.": "It works. Next.",
        "It works [x.py:L1-L2], then more.": "It works, then more.",
        "Before [x.py:L1-L2] after.": "Before after.",
        "[x.py:L1-L2] starts the line.": "starts the line.",
        "Line one\n[x.py:L1-L2] line two": "Line one\nline two",
        "Two [x.py:L1-L2][y.py:L1-L2] gone.": "Two gone.",
    }
    for written, expected in cases.items():
        assert run(written).text == expected, written


def test_a_valid_and_a_dropped_citation_side_by_side() -> None:
    result = run("Yes [app/utils.py:L1-L3] [nope.py:L1-L2].")
    assert result.text == "Yes [app/utils.py:L1-L3]." and result.found == 2 and result.dropped == 1


def test_brackets_that_are_not_citations_are_left_alone() -> None:
    answer = (
        "Use items[0] and [1] or [a note]. See [the docs](https://x.dev/a:L1) and `dict[str, int]`."
        " A [list, of, words] too."
    )
    result = run(answer)
    assert result.text == answer and result.found == 0


def test_a_citation_inside_a_code_fence_is_checked_like_any_other() -> None:
    result = run("```\nx  # [nope.py:L1-L2]\n```")
    assert result.dropped == 1 and "nope.py" not in result.text


def test_it_does_not_hang_on_adversarial_input() -> None:
    nasty = "[" + "a:L1" * 20000 + "\n" + "[" * 20000 + "]" * 20000 + " [ " * 5000
    assert run(nasty).found >= 0  # Completes quickly; the test timeout is the assertion


def test_a_long_answer_with_many_citations() -> None:
    answer = " ".join(f"claim {i} [app/utils.py:L{(i % 20) + 1}]" for i in range(2000))
    result = run(answer)
    assert result.found == 2000 and result.dropped == 0 and len(result.citations) == 20


def test_it_logs_nothing_itself(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        run("x [nope.py:L1-L2]")
    assert caplog.records == []  # The caller logs one line per answer, with the repository
