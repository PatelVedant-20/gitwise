"""Split source files into chunks: one per function, method or class, with line ranges.

Everything is expressed in whole lines of one list (`split_lines`), so a chunk's
`start_line` and `end_line` are 1-based and inclusive, exactly as an editor shows them,
and `content` is always `"\\n".join(lines[start_line - 1 : end_line])`. tree-sitter rows
are 0-based; the conversion happens in one place (`_to_chunk`).

Parsed text is only read, never executed.
"""

import logging
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from tree_sitter import Node, Query, QueryCursor, Tree

from app.services.filters import split_lines
from app.services.languages import get_language, get_parser, grammar_for_path

logger = logging.getLogger("app.parser")

# Approximate tokens as characters / 4, as agreed for embedding limits.
MAX_CHUNK_TOKENS = 1500
MAX_CHUNK_CHARS = MAX_CHUNK_TOKENS * 4
WINDOW_LINES = 60
WINDOW_OVERLAP = 10

QUERY_DIR = Path(__file__).parent / "queries" / "chunks"

CONTAINER_KINDS = frozenset({"class", "interface", "enum"})
FUNCTION_KINDS = frozenset({"function", "method"})
# Nodes that wrap a definition and belong to it: decorators, `export`.
WRAPPER_TYPES = frozenset({"decorated_definition", "export_statement"})
COMMENT_TYPES = frozenset({"comment", "line_comment", "block_comment"})
# Lines holding only brackets and separators are not worth a chunk of their own.
_TRIVIAL_LINE = re.compile(r"^[\s{}\[\]();,]*$")


@dataclass(frozen=True)
class Chunk:
    symbol: str | None
    kind: str  # function, method, class, interface, enum, type, module or window
    start_line: int  # 1-based
    end_line: int  # 1-based, inclusive
    content: str


@dataclass(frozen=True)
class _Segment:
    """A run of whole lines, 0-based and inclusive, owned by one symbol."""

    start: int
    end: int
    symbol: str | None
    kind: str


@dataclass(frozen=True)
class _Definition:
    node: Node
    name: str | None
    recv: str | None
    kind: str
    start: int  # 0-based row, including decorators, `export` and adjacent comments
    end: int  # 0-based row, inclusive


def parse_text(grammar: str, text: str) -> Tree | None:
    """Parse `text`, or None if the parser cannot (it never raises to the caller)."""
    try:
        return get_parser(grammar).parse(text.encode("utf-8"))
    except Exception:  # A grammar bug must not fail the whole import.
        logger.warning("parse failed", extra={"grammar": grammar})
        return None


def chunk_file(path: str, text: str, tree: Tree | None = None) -> list[Chunk]:
    """Chunks for one file. Pass `tree` to reuse a parse done for another purpose."""
    lines = split_lines(text)
    if not lines:
        return []
    grammar = grammar_for_path(path)
    if grammar is not None:
        tree = tree or parse_text(grammar, text)
        if tree is not None:
            return _symbol_chunks(grammar, tree, lines)
    return _window_chunks(lines)


# ---- symbol chunks ---------------------------------------------------------------------


@cache
def _chunk_query(grammar: str) -> Query:
    name = "typescript" if grammar == "tsx" else grammar
    source = (QUERY_DIR / f"{name}.scm").read_text(encoding="utf-8")
    return Query(get_language(grammar), source)


def _key(node: Node) -> tuple[int, int, str]:
    return (node.start_byte, node.end_byte, node.type)


def _row_span(node: Node) -> tuple[int, int]:
    end = node.end_point.row
    # A node that ends at column 0 stops at the end of the previous line.
    if node.end_point.column == 0 and end > node.start_point.row:
        end -= 1
    return node.start_point.row, end


def _expanded_start(node: Node) -> int:
    """First row of the definition: wrapper, decorators and directly adjacent comments."""
    outer = node
    while outer.parent is not None and outer.parent.type in WRAPPER_TYPES:
        outer = outer.parent
    start = outer.start_point.row
    previous = outer.prev_sibling
    while previous is not None and previous.type in COMMENT_TYPES:
        if previous.end_point.row < start - 1:
            break  # A blank line separates the comment from the definition.
        start = previous.start_point.row
        previous = previous.prev_sibling
    return start


def _expanded_end(node: Node) -> int:
    outer = node
    while outer.parent is not None and outer.parent.type in WRAPPER_TYPES:
        outer = outer.parent
    return _row_span(outer)[1]


def _text(node: Node | None) -> str | None:
    if node is None or node.text is None:
        return None
    return node.text.decode("utf-8", errors="replace")


def _definitions(grammar: str, tree: Tree) -> list[_Definition]:
    query = _chunk_query(grammar)
    found: dict[tuple[int, int, str], _Definition] = {}
    for _, captures in QueryCursor(query).matches(tree.root_node):
        for capture, nodes in captures.items():
            if not capture.startswith("def."):
                continue
            node = nodes[0]
            name_nodes = captures.get("name")
            recv_nodes = captures.get("recv")
            found[_key(node)] = _Definition(
                node=node,
                name=_text(name_nodes[0]) if name_nodes else None,
                recv=_text(recv_nodes[0]) if recv_nodes else None,
                kind=capture.removeprefix("def."),
                start=_expanded_start(node),
                end=_expanded_end(node),
            )
    return sorted(found.values(), key=lambda d: (d.node.start_byte, -d.node.end_byte))


def _owning_definition(
    node: Node, known: dict[tuple[int, int, str], _Definition]
) -> _Definition | None:
    parent = node.parent
    while parent is not None:
        found = known.get(_key(parent))
        if found is not None:
            return found
        parent = parent.parent
    return None


def _complement(start: int, end: int, taken: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Row ranges inside [start, end] that no range in `taken` covers."""
    pieces: list[tuple[int, int]] = []
    cursor = start
    for t_start, t_end in sorted(taken):
        if t_start > cursor:
            pieces.append((cursor, t_start - 1))
        cursor = max(cursor, t_end + 1)
    if cursor <= end:
        pieces.append((cursor, end))
    return pieces


def _is_trivial(lines: list[str], start: int, end: int) -> bool:
    return all(_TRIVIAL_LINE.match(line) for line in lines[start : end + 1])


def _symbol_chunks(grammar: str, tree: Tree, lines: list[str]) -> list[Chunk]:
    definitions = _definitions(grammar, tree)
    known = {_key(d.node): d for d in definitions}

    # Keep top-level definitions, and functions directly inside a class. Anything nested
    # deeper (a helper inside a function, a class inside a class) stays in its parent.
    kept: list[tuple[_Definition, _Definition | None]] = []
    last_end = -1
    for definition in definitions:
        owner = _owning_definition(definition.node, known)
        if owner is not None and not (
            owner.kind in CONTAINER_KINDS
            and definition.kind in FUNCTION_KINDS
            and _owning_definition(owner.node, known) is None
        ):
            continue
        if owner is None:
            if definition.start <= last_end:
                continue  # Shares a line with the previous definition.
            last_end = definition.end
        kept.append((definition, owner))

    methods_of: dict[tuple[int, int, str], list[_Definition]] = {}
    for definition, owner in kept:
        if owner is not None:
            methods_of.setdefault(_key(owner.node), []).append(definition)

    segments: list[_Segment] = []
    for definition, owner in kept:
        if owner is not None:
            symbol = f"{owner.name}.{definition.name}" if owner.name else definition.name
            # Python has no separate method syntax: a function inside a class is a method.
            segments.append(_Segment(definition.start, definition.end, symbol, "method"))
            continue
        symbol = (
            f"{definition.recv}.{definition.name}"
            if definition.recv and definition.name
            else definition.name
        )
        methods = methods_of.get(_key(definition.node), [])
        if not methods:
            segments.append(_Segment(definition.start, definition.end, symbol, definition.kind))
            continue
        # A class with methods: its own chunk(s) hold the lines between the methods.
        taken = [(m.start, m.end) for m in methods]
        for start, end in _complement(definition.start, definition.end, taken):
            if not _is_trivial(lines, start, end):
                segments.append(_Segment(start, end, symbol, definition.kind))

    # Everything outside a symbol (imports, constants, scripts) becomes module chunks.
    covered = [(s.start, s.end) for s in segments]
    covered += [(d.start, d.end) for d, owner in kept if owner is None]
    for start, end in _complement(0, len(lines) - 1, covered):
        if not _is_trivial(lines, start, end):
            segments.append(_Segment(start, end, None, "module"))

    segments.sort(key=lambda s: (s.start, s.end))
    return [chunk for segment in segments for chunk in _to_chunks(lines, segment)]


def uncovered_lines(text: str, chunks: list[Chunk]) -> list[tuple[int, str]]:
    """(line, text) for every line with code that no chunk holds. Lines are 1-based.

    Chunks leave out blank lines and runs of lone brackets (a class's closing brace), which
    would only be noise to search. They are returned here so the whole file can be shown.
    """
    lines = split_lines(text)
    covered = [False] * len(lines)
    for chunk in chunks:
        for row in range(max(chunk.start_line - 1, 0), min(chunk.end_line, len(lines))):
            covered[row] = True
    return [(row + 1, line) for row, line in enumerate(lines) if not covered[row] and line.strip()]


# ---- windows and splitting -------------------------------------------------------------


def _window_chunks(lines: list[str]) -> list[Chunk]:
    """60-line windows with 10 lines of overlap, for files we cannot parse."""
    step = WINDOW_LINES - WINDOW_OVERLAP
    chunks: list[Chunk] = []
    for start in range(0, len(lines), step):
        end = min(start + WINDOW_LINES, len(lines)) - 1
        if not any(line.strip() for line in lines[start : end + 1]):
            continue
        chunks.extend(_to_chunks(lines, _Segment(start, end, None, "window")))
        if end == len(lines) - 1:
            break  # The last window already reaches the end; do not emit a tail inside it.
    return chunks


def _to_chunks(lines: list[str], segment: _Segment) -> list[Chunk]:
    """Turn one segment into chunks, splitting any that is too big."""
    chunks: list[Chunk] = []
    for piece_start, piece_end in _split_rows(lines, segment.start, segment.end):
        # Blank lines at the edges are separators, not content.
        start, end = piece_start, piece_end
        while start <= end and not lines[start].strip():
            start += 1
        while end >= start and not lines[end].strip():
            end -= 1
        if start > end:
            continue
        content = "\n".join(lines[start : end + 1])
        chunks.append(
            Chunk(
                symbol=segment.symbol,
                kind=segment.kind,
                start_line=start + 1,  # 0-based row -> 1-based line
                end_line=end + 1,  # still inclusive
                content=content,
            )
        )
    return chunks


def _split_rows(lines: list[str], start: int, end: int) -> list[tuple[int, int]]:
    """Cut [start, end] into pieces of at most MAX_CHUNK_CHARS, at blank lines if possible."""
    pieces: list[tuple[int, int]] = []
    piece_start = start
    size = 0
    last_blank: int | None = None
    row = start
    while row <= end:
        added = len(lines[row]) + 1
        if size + added > MAX_CHUNK_CHARS and row > piece_start:
            # Prefer the last blank line in the second half of the piece.
            cut = row - 1
            if last_blank is not None and last_blank > piece_start + (row - piece_start) // 2:
                cut = last_blank
            pieces.append((piece_start, cut))
            piece_start = cut + 1
            row = piece_start
            size = 0
            last_blank = None
            continue
        size += added
        if not lines[row].strip():
            last_blank = row
        row += 1
    if piece_start <= end:
        pieces.append((piece_start, end))
    return pieces
