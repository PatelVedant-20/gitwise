"""The hotspot score is a pure function, so these are exact known answers."""

import random

from app.analysis.hotspots import TOP_N, FileSignal, score_hotspots


def sig(path: str, churn: int, complexity: int | None) -> FileSignal:
    return FileSignal(path, churn, complexity)


def ranking(files: list[FileSignal], limit: int = TOP_N) -> list[tuple[str, float]]:
    return [(h.path, h.score) for h in score_hotspots(files, limit)]


def test_known_scores() -> None:
    files = [sig("a", 10, 20), sig("b", 5, 20), sig("c", 10, 10), sig("d", 2, 4)]
    result = {h.path: h for h in score_hotspots(files)}
    assert result["a"].score == 1.0
    assert (result["b"].churn_norm, result["b"].complexity_norm, result["b"].score) == (
        0.5,
        1.0,
        0.5,
    )
    assert (result["c"].churn_norm, result["c"].complexity_norm, result["c"].score) == (
        1.0,
        0.5,
        0.5,
    )
    assert (result["d"].churn_norm, result["d"].complexity_norm, result["d"].score) == (
        0.2,
        0.2,
        0.04,
    )
    assert (result["a"].churn, result["a"].max_ccn) == (10, 20)


def test_ranking_and_tie_breaks() -> None:
    files = [sig("b", 5, 20), sig("c", 10, 10), sig("a", 10, 20), sig("z", 10, 10), sig("d", 2, 4)]
    # b, c and z all score 0.5. A tie goes to the file with more churn, then more
    # complexity, then the lower path: c and z (churn 10) beat b (churn 5), and c < z.
    assert [p for p, _ in ranking(files)] == ["a", "c", "z", "b", "d"]


def test_a_tie_on_both_factors_falls_back_to_the_path() -> None:
    files = [sig("m.py", 4, 8), sig("b.py", 4, 8), sig("x.py", 8, 4), sig("a.py", 2, 2)]
    # m, b and x all have churn*ccn = 32 / 32. x has more churn so it leads; then b, m by name.
    assert [p for p, _ in ranking(files)] == ["x.py", "b.py", "m.py", "a.py"]


def test_the_factors_multiply_so_one_zero_removes_the_file() -> None:
    files = [sig("busy_but_simple", 50, 0), sig("complex_but_frozen", 0, 50), sig("both", 5, 5)]
    # "both" has a tenth of the highest churn and a tenth of the highest complexity.
    assert ranking(files) == [("both", 0.01)]


def test_empty_input() -> None:
    assert score_hotspots([]) == []


def test_no_churn_at_all() -> None:
    assert score_hotspots([sig("a", 0, 30), sig("b", 0, 5)]) == []


def test_no_complexity_at_all() -> None:
    assert score_hotspots([sig("a", 9, 0), sig("b", 3, None)]) == []


def test_unmeasured_complexity_counts_as_zero() -> None:
    files = [sig("doc.md", 40, None), sig("code.py", 4, 6)]
    assert [h.path for h in score_hotspots(files)] == ["code.py"]
    # doc.md has the highest churn, so it still sets the scale for churn.
    assert score_hotspots(files)[0].churn_norm == 0.1


def test_a_single_file() -> None:
    [only] = score_hotspots([sig("a", 3, 7)])
    assert (only.churn_norm, only.complexity_norm, only.score) == (1.0, 1.0, 1.0)


def test_negative_numbers_are_treated_as_zero() -> None:
    assert score_hotspots([sig("a", -5, 10), sig("b", 5, -10)]) == []


def test_only_the_top_twenty_are_returned() -> None:
    files = [sig(f"f{i:02d}.py", i + 1, i + 1) for i in range(30)]
    result = score_hotspots(files)
    assert len(result) == TOP_N == 20
    assert result[0].path == "f29.py" and result[-1].path == "f10.py"
    assert [h.score for h in result] == sorted((h.score for h in result), reverse=True)
    assert len(score_hotspots(files, limit=3)) == 3 and score_hotspots(files, limit=0) == []


def test_scores_stay_between_zero_and_one() -> None:
    rng = random.Random(7)
    files = [
        sig(f"f{i}", rng.randint(0, 40), rng.choice([None, 0, *range(1, 60)])) for i in range(200)
    ]
    for h in score_hotspots(files):
        assert 0 < h.score <= 1 and 0 < h.churn_norm <= 1 and 0 < h.complexity_norm <= 1
        assert abs(h.score - h.churn_norm * h.complexity_norm) < 1e-3


def test_the_order_does_not_depend_on_the_input_order() -> None:
    rng = random.Random(3)
    files = [sig(f"f{i}", rng.randint(1, 9), rng.randint(1, 9)) for i in range(80)]
    expected = score_hotspots(files)
    for seed in range(5):
        shuffled = files[:]
        random.Random(seed).shuffle(shuffled)
        assert score_hotspots(shuffled) == expected


def test_accepts_any_iterable() -> None:
    assert [h.path for h in score_hotspots(iter([sig("a", 1, 1)]))] == ["a"]
