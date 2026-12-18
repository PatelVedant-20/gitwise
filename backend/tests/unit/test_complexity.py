import pytest

from app.analysis.complexity import (
    COMPLEX_FUNCTION,
    FILE_LINES_LIMIT,
    FUNCTION_CCN_LIMIT,
    LARGE_FILE,
    flag_reasons,
    measure_file,
)
from app.services.parser import chunk_file
from tests.sample_repo import FIXTURE_DIR


def sample(path: str) -> str:
    return (FIXTURE_DIR / path).read_text(encoding="utf-8")


def ccns(path: str) -> dict[str, int]:
    return {f.name: f.ccn for f in measure_file(path, sample(path)).functions}


def python_function_with(branches: int) -> str:
    """A function whose cyclomatic complexity is exactly 1 + branches."""
    body = "".join(f"    if x == {i}:\n        return {i}\n" for i in range(branches))
    return f"def f(x):\n{body}    return -1\n"


# ---- known answers on the sample repository ---------------------------------------------


def test_python_complexity_of_the_sample_repo() -> None:
    assert ccns("app/service.py") == {
        "process": 23,
        "describe": 1,
        "refund": 3,
        "__init__": 1,
        "add": 1,
        "balance": 2,
    }
    assert measure_file("app/service.py", sample("app/service.py")).max_ccn == 23
    assert measure_file("app/utils.py", sample("app/utils.py")).max_ccn == 1
    assert ccns("app/models.py") == {"__init__": 1, "total": 2, "summary": 1}


def test_typescript_complexity_of_the_sample_repo() -> None:
    assert ccns("web/api.ts") == {"fetchJson": 1, "priceLabel": 1, "constructor": 1, "get": 1}
    assert ccns("web/components/Button.tsx") == {"Button": 1}


def test_function_lines_agree_with_the_chunker() -> None:
    """Both tools must describe the same function with the same 1-based, inclusive lines."""
    path = "app/service.py"
    chunks = {c.symbol: (c.start_line, c.end_line) for c in chunk_file(path, sample(path))}
    process = next(f for f in measure_file(path, sample(path)).functions if f.name == "process")
    assert (process.start_line, process.end_line) == chunks["process"] == (7, 41)


def test_other_languages() -> None:
    go = (
        "package main\n\nfunc f(x int) int {\n"
        "\tif x > 1 && x < 5 {\n\t\treturn 1\n\t}\n\treturn 0\n}\n"
    )
    java = "class A {\n  int f(int x) {\n    if (x > 1) { return 1; }\n    return 0;\n  }\n}\n"
    js = "const f = (x) => { if (x) { return 1; } return 0; };\n"
    assert measure_file("main.go", go).max_ccn == 3
    assert measure_file("A.java", java).max_ccn == 2
    assert measure_file("f.js", js).max_ccn == 2
    assert measure_file("f.mjs", js).max_ccn == 2
    assert measure_file("f.jsx", js).max_ccn == 2


# ---- edges -----------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["README.md", "data.json", "style.css", "noext", "x.rs"])
def test_unsupported_languages_are_unmeasured(path: str) -> None:
    assert measure_file(path, "if (a) { b }").max_ccn is None


def test_supported_files_without_functions_measure_zero() -> None:
    assert measure_file("a.py", "").max_ccn == 0
    assert measure_file("a.py", "X = 1\n").max_ccn == 0
    assert measure_file("app/__init__.py", "").max_ccn == 0


def test_extension_case_is_ignored() -> None:
    assert measure_file("A.PY", python_function_with(2)).max_ccn == 3


@pytest.mark.parametrize("name", ["b.py", "b.ts", "b.go", "b.java", "b.js"])
@pytest.mark.parametrize(
    "garbage", ["def (:\n  if", "\x00\x01\x02", "}}}}{{{{", "x" * 50_000, "if " * 20_000]
)
def test_garbage_never_raises(name: str, garbage: str) -> None:
    result = measure_file(name, garbage)
    assert result.max_ccn is None or result.max_ccn >= 0


def test_lizard_notices_do_not_reach_stdout(capsys: pytest.CaptureFixture[str]) -> None:
    measure_file("b.ts", "((((" * 20_000)
    assert capsys.readouterr().out == ""


def test_a_huge_function_is_measured() -> None:
    assert measure_file("big.py", python_function_with(5_000)).max_ccn == 5_001


# ---- flags -----------------------------------------------------------------------------


def test_thresholds_are_the_ones_in_the_brief() -> None:
    assert (FUNCTION_CCN_LIMIT, FILE_LINES_LIMIT) == (15, 500)


def test_a_function_at_the_limit_is_not_flagged_but_one_above_it_is() -> None:
    at_limit = measure_file("a.py", python_function_with(14))
    over = measure_file("a.py", python_function_with(15))
    assert (at_limit.max_ccn, over.max_ccn) == (15, 16)
    assert flag_reasons(at_limit.max_ccn, 10) == []
    assert flag_reasons(over.max_ccn, 10) == [COMPLEX_FUNCTION]


def test_a_file_of_500_lines_is_not_flagged_but_501_is() -> None:
    assert flag_reasons(1, 500) == []
    assert flag_reasons(1, 501) == [LARGE_FILE]


def test_both_reasons_and_unmeasured_files() -> None:
    assert flag_reasons(40, 900) == [COMPLEX_FUNCTION, LARGE_FILE]
    assert flag_reasons(None, 900) == [LARGE_FILE]
    assert flag_reasons(None, 10) == []
    assert flag_reasons(0, 0) == []
