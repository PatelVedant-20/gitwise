import time

import pytest

from app.services.filters import decode, split_lines
from app.services.parser import MAX_CHUNK_CHARS, Chunk, chunk_file


def assert_lines_match_source(text: str, chunks: list[Chunk]) -> None:
    """The contract citations rely on: slicing the file by the line range gives the content."""
    lines = split_lines(text)
    for chunk in chunks:
        assert 1 <= chunk.start_line <= chunk.end_line <= len(lines), chunk
        assert chunk.content == "\n".join(lines[chunk.start_line - 1 : chunk.end_line]), chunk


def by_symbol(chunks: list[Chunk]) -> dict[str | None, Chunk]:
    """First chunk of each symbol (a class with methods has several)."""
    found: dict[str | None, Chunk] = {}
    for chunk in chunks:
        found.setdefault(chunk.symbol, chunk)
    return found


def line_of(text: str, needle: str) -> int:
    """1-based number of the first line containing `needle`, found independently of the parser."""
    for number, line in enumerate(text.split("\n"), start=1):
        if needle in line:
            return number
    raise AssertionError(f"{needle!r} not in text")


PYTHON = '''"""Module docstring."""
import os

LIMIT = 10


def top(a, b):
    """Add."""
    def inner():
        return 1
    return a + b + inner()


@decorator
def decorated(x):
    return x


# Leading comment for Greeter.
class Greeter:
    """A greeter."""

    prefix = "hi"

    def __init__(self, name):
        self.name = name

    @property
    def shout(self):
        return self.name.upper()

    class Inner:
        def nested(self):
            pass


if __name__ == "__main__":
    top(1, 2)
'''


def test_python_symbols_and_exact_line_ranges() -> None:
    chunks = chunk_file("app/mod.py", PYTHON)
    assert_lines_match_source(PYTHON, chunks)
    named = by_symbol(chunks)

    top = named["top"]
    assert (top.kind, top.start_line, top.end_line) == (
        "function",
        line_of(PYTHON, "def top"),
        line_of(PYTHON, "return a + b + inner()"),
    )
    assert "def inner" in top.content  # nested helpers stay inside their parent
    assert "inner" not in {c.symbol for c in chunks}

    decorated = named["decorated"]
    assert decorated.start_line == line_of(PYTHON, "@decorator")  # decorator included
    assert decorated.content.startswith("@decorator")
    assert decorated.end_line == line_of(PYTHON, "    return x")

    greeter = named["Greeter"]
    assert greeter.kind == "class"
    assert greeter.start_line == line_of(PYTHON, "# Leading comment")  # comment included
    assert greeter.content.startswith("# Leading comment")

    init = named["Greeter.__init__"]
    init_line = line_of(PYTHON, "def __init__")
    assert (init.kind, init.start_line, init.end_line) == ("method", init_line, init_line + 1)
    shout = named["Greeter.shout"]
    assert shout.content.startswith("    @property")
    assert "Greeter.nested" not in named and "Inner.nested" not in named


def test_python_module_level_code_becomes_module_chunks() -> None:
    chunks = chunk_file("app/mod.py", PYTHON)
    modules = [c for c in chunks if c.kind == "module"]
    assert all(c.symbol is None for c in modules)
    assert modules[0].start_line == 1
    assert "import os" in modules[0].content and "LIMIT = 10" in modules[0].content
    assert any("__main__" in c.content for c in modules)


def test_class_chunk_holds_only_the_non_method_lines() -> None:
    chunks = chunk_file("app/mod.py", PYTHON)
    greeter = [c for c in chunks if c.symbol == "Greeter"]
    assert len(greeter) >= 1
    assert 'prefix = "hi"' in greeter[0].content
    assert "def __init__" not in greeter[0].content


def test_chunks_do_not_overlap_and_cover_every_non_blank_line() -> None:
    chunks = chunk_file("app/mod.py", PYTHON)
    seen: set[int] = set()
    for chunk in chunks:
        rows = set(range(chunk.start_line, chunk.end_line + 1))
        assert not rows & seen, f"overlap in {chunk.symbol}"
        seen |= rows
    for number, line in enumerate(split_lines(PYTHON), start=1):
        if line.strip():
            assert number in seen, f"line {number} is in no chunk: {line!r}"


TYPESCRIPT = """import { x } from "./x";

export interface Options {
  verbose: boolean;
}

export type Id = string;

export enum Color { Red, Green }

/** Adds numbers. */
export function add(a: number, b: number): number {
  return a + b;
}

export const double = (n: number): number => n * 2;

const notAFunction = 42;

export class Calculator {
  total = 0;

  add(n: number): this {
    this.total += n;
    return this;
  }

  static create(): Calculator {
    return new Calculator();
  }
}

export default function main() {
  const helper = () => 1;
  return helper();
}
"""


def test_typescript_symbols() -> None:
    chunks = chunk_file("src/calc.ts", TYPESCRIPT)
    assert_lines_match_source(TYPESCRIPT, chunks)
    named = by_symbol(chunks)
    assert named["Options"].kind == "interface"
    assert named["Id"].kind == "type"
    assert named["Color"].kind == "enum"

    add = named["add"]
    first = line_of(TYPESCRIPT, "/** Adds numbers. */")
    assert (add.kind, add.start_line, add.end_line) == ("function", first, first + 3)
    assert add.content.startswith("/** Adds numbers. */")  # comment adjacent: included
    assert "export function add" in add.content  # `export` is part of the chunk

    double = named["double"]
    where = line_of(TYPESCRIPT, "export const double")
    assert (double.kind, double.start_line, double.end_line) == ("function", where, where)

    assert named["Calculator.add"].kind == "method"
    assert named["Calculator.create"].start_line == line_of(TYPESCRIPT, "static create")
    assert "helper" not in {c.symbol for c in chunks}  # nested arrow function
    assert "notAFunction" not in {c.symbol for c in chunks}
    assert any("notAFunction" in c.content and c.kind == "module" for c in chunks)


def test_tsx_file() -> None:
    source = 'export function App(): JSX.Element {\n  return <div className="a">hi</div>;\n}\n'
    chunks = chunk_file("src/App.tsx", source)
    assert [(c.symbol, c.kind) for c in chunks] == [("App", "function")]
    assert_lines_match_source(source, chunks)


def test_javascript_file() -> None:
    source = (
        "const add = (a, b) => a + b;\n"
        "function sub(a, b) {\n  return a - b;\n}\n"
        "class K {\n  m() { return 1; }\n}\n"
    )
    chunks = chunk_file("lib.js", source)
    assert_lines_match_source(source, chunks)
    assert {c.symbol for c in chunks if c.symbol} == {"add", "sub", "K", "K.m"}


def test_go_file() -> None:
    source = """package main

type Server struct {
\tPort int
}

// Start runs it.
func (s *Server) Start() error {
\treturn nil
}

func main() {
}
"""
    chunks = chunk_file("main.go", source)
    assert_lines_match_source(source, chunks)
    named = by_symbol(chunks)
    assert named["Server"].kind == "class"
    start = named["Server.Start"]
    comment = line_of(source, "// Start runs it.")
    assert (start.kind, start.start_line, start.end_line) == ("method", comment, comment + 3)
    assert named["main"].kind == "function"


def test_java_file() -> None:
    source = """package a;

public class Greeter {
    private String name;

    public Greeter(String name) {
        this.name = name;
    }

    public String greet() {
        return "hi " + name;
    }
}
"""
    chunks = chunk_file("Greeter.java", source)
    assert_lines_match_source(source, chunks)
    named = by_symbol(chunks)
    assert named["Greeter.Greeter"].kind == "method"  # the constructor
    assert named["Greeter.greet"].kind == "method"
    assert "private String name" in named["Greeter"].content
    # The lone closing brace of the class is not a chunk of its own.
    assert all(c.content.strip() != "}" for c in chunks)


def test_unsupported_language_uses_overlapping_windows() -> None:
    text = "\n".join(f"line {i}" for i in range(1, 131)) + "\n"  # 130 lines
    chunks = chunk_file("notes.txt", text)
    assert_lines_match_source(text, chunks)
    assert [(c.start_line, c.end_line) for c in chunks] == [(1, 60), (51, 110), (101, 130)]
    assert all(c.kind == "window" and c.symbol is None for c in chunks)


def test_short_unsupported_file_is_one_window() -> None:
    chunks = chunk_file("README.md", "# Title\n\ntext\n")
    assert [(c.start_line, c.end_line) for c in chunks] == [(1, 3)]


def test_window_that_reaches_the_end_does_not_add_a_tail() -> None:
    text = "\n".join(str(i) for i in range(100)) + "\n"
    chunks = chunk_file("data.txt", text)
    assert [(c.start_line, c.end_line) for c in chunks] == [(1, 60), (51, 100)]


def test_empty_and_blank_files_have_no_chunks() -> None:
    assert chunk_file("a.py", "") == []
    assert chunk_file("a.py", "\n\n  \n") == []
    assert chunk_file("a.txt", "\n\n") == []


def test_file_without_symbols_is_one_module_chunk() -> None:
    source = "import os\nprint(os.getcwd())\n"
    chunks = chunk_file("script.py", source)
    assert [(c.kind, c.start_line, c.end_line) for c in chunks] == [("module", 1, 2)]


def test_crlf_gives_the_same_chunks_as_lf() -> None:
    crlf = PYTHON.replace("\n", "\r\n")
    normalised = decode(crlf.encode())
    assert normalised is not None
    assert chunk_file("m.py", normalised) == chunk_file("m.py", PYTHON)


def test_line_numbers_are_correct_after_multibyte_characters() -> None:
    source = 'GREETING = "héllo wörld ✓ 日本語"\n\n\ndef f():\n    return "ünï"\n'
    chunks = chunk_file("u.py", source)
    assert_lines_match_source(source, chunks)
    assert (by_symbol(chunks)["f"].start_line, by_symbol(chunks)["f"].end_line) == (4, 5)


def test_form_feed_and_unicode_separators_do_not_shift_line_numbers() -> None:
    source = 'X = "a\x0cb c"\n\n\ndef f():\n    return 1\n'
    chunks = chunk_file("sep.py", source)
    assert_lines_match_source(source, chunks)
    assert by_symbol(chunks)["f"].start_line == 4


def test_syntax_errors_do_not_crash_and_still_cover_the_file() -> None:
    source = "def broken(:\n    pass\n\ndef fine():\n    return 1\n\nclass (\n"
    chunks = chunk_file("bad.py", source)
    assert_lines_match_source(source, chunks)
    assert "fine" in {c.symbol for c in chunks}


def test_oversized_function_is_split_within_the_limit() -> None:
    body = "".join(f"    value_{i} = {i} * 2\n" for i in range(600))
    source = f"def huge():\n{body}    return 0\n"
    chunks = chunk_file("big.py", source)
    assert_lines_match_source(source, chunks)
    assert len(chunks) > 1
    assert all(len(c.content) <= MAX_CHUNK_CHARS for c in chunks)
    assert all(c.symbol == "huge" and c.kind == "function" for c in chunks)
    # Pieces are contiguous and complete.
    assert chunks[0].start_line == 1
    for before, after in zip(chunks, chunks[1:], strict=False):
        assert after.start_line == before.end_line + 1
    assert chunks[-1].end_line == len(split_lines(source))


def test_split_prefers_a_blank_line() -> None:
    def block(name: str) -> str:
        return "".join(f"    {name}_{i:04d} = {i} * 2  # padding\n" for i in range(150))

    source = "def f():\n" + block("a") + "\n" + block("b") + "    return 0\n"
    chunks = chunk_file("blank.py", source)
    assert_lines_match_source(source, chunks)
    assert len(chunks) == 2
    blank = source.split("\n").index("") + 1  # the only blank line, between the two blocks
    assert chunks[0].end_line == blank - 1  # cut at the blank line, not mid-block
    assert chunks[1].start_line == blank + 1


def test_twenty_thousand_line_file() -> None:
    parts = [f"def func_{i}(x):\n    return x + {i}\n" for i in range(5000)]
    parts += [f"CONSTANT_{i} = {i}\n" for i in range(10000)]
    source = "".join(parts)
    assert len(split_lines(source)) == 20000
    started = time.perf_counter()
    chunks = chunk_file("huge.py", source)
    assert time.perf_counter() - started < 10
    assert_lines_match_source(source, chunks)
    functions = [c for c in chunks if c.kind == "function"]
    assert len(functions) == 5000
    assert functions[-1].symbol == "func_4999"
    assert (functions[-1].start_line, functions[-1].end_line) == (9999, 10000)


def test_twenty_thousand_line_text_file_windows() -> None:
    source = "".join(f"row {i}\n" for i in range(20000))
    chunks = chunk_file("big.csv", source)
    assert_lines_match_source(source, chunks)
    assert chunks[-1].end_line == 20000
    assert len(chunks) == 400


@pytest.mark.parametrize("name", ["a.py", "a.ts", "a.tsx", "a.js", "a.go", "a.java", "a.txt"])
def test_whitespace_only_content_never_produces_chunks(name: str) -> None:
    assert chunk_file(name, "   \n\t\n") == []
