import pytest

from app.services.languages import (
    GRAMMAR_BY_EXTENSION,
    get_parser,
    grammar_for_path,
    language_for_path,
)

SAMPLES = {
    "python": b"def f(x):\n    return x + 1\n",
    "javascript": b"const f = (x) => <div>{x}</div>;\nfunction g() {}\n",
    "typescript": b"interface A { x: number }\nfunction f(a: A): number { return a.x }\n",
    "tsx": b"const A = (p: { x: number }) => <div>{p.x}</div>;\n",
    "go": b"package main\n\nfunc main() {}\n",
    "java": b"class A { int f() { return 1; } }\n",
}


@pytest.mark.parametrize("grammar", sorted(SAMPLES))
def test_every_grammar_loads_and_parses_without_errors(grammar: str) -> None:
    tree = get_parser(grammar).parse(SAMPLES[grammar])
    assert not tree.root_node.has_error


def test_every_mapped_grammar_has_a_sample() -> None:
    assert set(GRAMMAR_BY_EXTENSION.values()) == set(SAMPLES)


def test_parsers_are_reused() -> None:
    assert get_parser("python") is get_parser("python")


def test_unknown_grammar_fails_loudly() -> None:
    with pytest.raises(LookupError):
        get_parser("not-a-language")


@pytest.mark.parametrize(
    ("path", "grammar", "language"),
    [
        ("app/main.py", "python", "python"),
        ("stubs/x.pyi", "python", "python"),
        ("web/app.js", "javascript", "javascript"),
        ("web/App.jsx", "javascript", "javascript"),
        ("web/lib.mjs", "javascript", "javascript"),
        ("web/lib.ts", "typescript", "typescript"),
        ("web/App.tsx", "tsx", "typescript"),
        ("cmd/main.go", "go", "go"),
        ("src/Main.java", "java", "java"),
        ("README.md", None, "markdown"),
        ("config.yaml", None, "yaml"),
        ("Makefile", None, None),
        ("noext", None, None),
        (".py", None, None),  # a dotfile, not an extension
    ],
)
def test_path_mapping(path: str, grammar: str | None, language: str | None) -> None:
    assert grammar_for_path(path) == grammar
    assert language_for_path(path) == language


def test_extensions_are_case_insensitive() -> None:
    assert grammar_for_path("A/B.PY") == "python"
    assert grammar_for_path("A/B.TsX") == "tsx"
