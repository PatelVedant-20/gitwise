"""Reciprocal rank fusion and the search-term extraction, both pure."""

import pytest

from app.services.retrieval import MAX_TERMS, rrf_fuse, search_terms


def test_a_single_ranking_keeps_its_order_with_decreasing_scores() -> None:
    fused = rrf_fuse([["a", "b", "c"]])
    assert [item for item, _ in fused] == ["a", "b", "c"]
    assert [score for _, score in fused] == pytest.approx([1 / 61, 1 / 62, 1 / 63])


def test_an_item_in_both_rankings_adds_its_two_scores() -> None:
    fused = dict(rrf_fuse([["a", "b"], ["b", "a"]]))
    assert fused["a"] == pytest.approx(1 / 61 + 1 / 62)
    assert fused["b"] == pytest.approx(1 / 62 + 1 / 61)


def test_agreement_beats_a_single_first_place() -> None:
    # "x" is first in one list only; "shared" is second in both.
    fused = rrf_fuse([["x", "shared"], ["y", "shared"]])
    assert [item for item, _ in fused][0] == "shared"
    assert dict(fused)["shared"] == pytest.approx(2 / 62)


def test_the_documented_formula_with_k_60() -> None:
    fused = dict(rrf_fuse([["a", "b", "c"], ["c", "a"]], k=60))
    assert fused["a"] == pytest.approx(1 / 61 + 1 / 62)
    assert fused["b"] == pytest.approx(1 / 62)
    assert fused["c"] == pytest.approx(1 / 63 + 1 / 61)


def test_k_changes_how_much_the_top_ranks_dominate() -> None:
    small = dict(rrf_fuse([["a", "b"]], k=1))
    assert small["a"] == pytest.approx(1 / 2) and small["b"] == pytest.approx(1 / 3)


def test_ties_go_to_the_better_rank_then_to_the_first_seen() -> None:
    # a and b both score 1/61 + 1/62, but a was first once. c and d tie exactly too.
    assert [i for i, _ in rrf_fuse([["a", "b"], ["b", "a"]])][:2] == ["a", "b"]
    # Same score, different best rank: p is first in one list, q second in both lists' mirror.
    fused = rrf_fuse([["p", "q"], ["q", "p"]])
    assert dict(fused)["p"] == pytest.approx(dict(fused)["q"])
    assert [i for i, _ in fused] == ["p", "q"]  # First seen wins the tie


def test_a_repeat_inside_one_ranking_counts_once() -> None:
    assert dict(rrf_fuse([["a", "a", "b"]]))["a"] == pytest.approx(1 / 61)
    assert dict(rrf_fuse([["a", "a", "b"]]))["b"] == pytest.approx(1 / 63)  # Position is kept


def test_empty_inputs() -> None:
    assert rrf_fuse([]) == []
    assert rrf_fuse([[], []]) == []
    assert [i for i, _ in rrf_fuse([[], ["a"]])] == ["a"]


def test_it_works_with_any_hashable_ids() -> None:
    assert [i for i, _ in rrf_fuse([[3, 1], [1]])] == [1, 3]
    assert [i for i, _ in rrf_fuse([[("f", 1)], [("f", 1)]])] == [("f", 1)]


def test_the_result_is_deterministic() -> None:
    rankings = [[1, 2, 3, 4], [4, 3, 5], [2, 5]]
    assert rrf_fuse(rankings) == rrf_fuse(rankings)


# ---- search terms ---------------------------------------------------------------------------


def test_a_question_keeps_its_content_words_and_drops_the_filler() -> None:
    assert search_terms("Where is the password hashed?") == ["password", "hashed"]


def test_identifiers_and_paths_stay_whole() -> None:
    assert search_terms("what does get_user_name do in app/auth/login.py") == [
        "get_user_name",
        "app/auth/login.py",
    ]
    assert search_terms("see v1.2.3 and a-b:c") == ["see", "v1.2.3", "a-b:c"]


def test_a_camel_case_word_also_yields_its_parts_as_one_term() -> None:
    assert search_terms("getUserName") == ["getUserName", "get User Name"]
    assert search_terms("HTTPServer") == ["HTTPServer", "HTTP Server"]
    assert search_terms("parseJSON2") == ["parseJSON2", "parse JSON2"]


def test_repeats_are_dropped_case_insensitively() -> None:
    assert search_terms("Login login LOGIN logout") == ["Login", "logout"]


@pytest.mark.parametrize(
    "query", ["", "   ", "!!! ???", "&|!():*<->", "\x00", "the a is of", "---", "..."]
)
def test_queries_with_nothing_to_search_for_give_no_terms(query: str) -> None:
    assert search_terms(query) == []


def test_query_syntax_characters_never_survive_into_a_term() -> None:
    for term in search_terms("foo & bar | !baz (qux) 'quote' \"dq\" a:*b <-> c \\ ; DROP TABLE x"):
        assert not set(term) & set("&|!()'\"\\;<>*")


def test_only_the_first_terms_are_kept_and_giant_words_are_ignored() -> None:
    many = " ".join(f"word{i}" for i in range(500))
    assert len(search_terms(many)) == MAX_TERMS
    assert search_terms("x" * 500 + " ok") == ["ok"]


def test_non_english_words_are_kept() -> None:
    assert search_terms("über Größe 数据") == ["über", "Größe", "数据"]
