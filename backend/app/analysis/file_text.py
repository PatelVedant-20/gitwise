"""Rebuilding a file from its indexed chunks, and checking the path asked for."""

import re
from collections.abc import Iterable

MAX_PATH_LENGTH = 1024
# The file endpoint returns at most this many characters. The noise filter already refuses
# files over 500 KB, so this only bites on unusually dense ones.
MAX_CONTENT_CHARS = 300_000

_DRIVE = re.compile(r"^[A-Za-z]:")


class InvalidPath(ValueError):
    """The path cannot be a repository-relative file path."""


def validate_repo_path(path: str) -> str:
    """The path unchanged if it is a plain relative path, otherwise InvalidPath.

    Files are looked up by exact path in the database and never opened on disk, so a path
    like `../../etc/passwd` could not escape anyway. It is rejected up front so that stays
    true if the lookup ever changes.
    """
    if not path or len(path) > MAX_PATH_LENGTH:
        raise InvalidPath("The path is empty or too long.")
    if any(ord(c) < 32 or ord(c) == 127 for c in path):
        raise InvalidPath("The path contains control characters.")
    if "\\" in path or path.startswith("/") or _DRIVE.match(path):
        raise InvalidPath("The path must be relative and use forward slashes.")
    if any(part in ("", ".", "..") for part in path.split("/")):
        raise InvalidPath("The path must not contain empty, . or .. segments.")
    return path


def reconstruct_lines(
    chunks: Iterable[tuple[int, int, str]],
    uncovered: Iterable[tuple[int, str]],
    loc: int,
) -> list[str]:
    """The file's lines, from chunks (start, end, content; 1-based, inclusive) and the
    uncovered lines (number, text) that no chunk holds.

    Lines in neither are blank. Overlapping chunks (text windows) hold the same text. A line
    of only whitespace is returned empty, wherever it sat.
    """
    lines = [""] * loc
    for start, end, content in chunks:
        for offset, text in enumerate(content.split("\n")):
            number = start - 1 + offset
            if start - 1 <= number < min(end, loc):
                lines[number] = text
    for number, text in uncovered:
        if 1 <= number <= loc:
            lines[number - 1] = text
    return [line if line.strip() else "" for line in lines]


def clip(lines: list[str], max_chars: int = MAX_CONTENT_CHARS) -> tuple[str, bool]:
    """Join lines, stopping at whole lines before `max_chars`. Returns (text, truncated)."""
    used = 0
    for index, line in enumerate(lines):
        used += len(line) + 1
        if used > max_chars:
            return "\n".join(lines[:index]), True
    return "\n".join(lines), False
