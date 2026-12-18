"""Decide which files of a downloaded repository are worth indexing, and read them as text.

Files are only ever read, never executed or imported.
"""

import logging
import os
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path, PurePosixPath

logger = logging.getLogger("app.filters")

MAX_FILE_BYTES = 500 * 1024
BINARY_SNIFF_BYTES = 8 * 1024
# A line this long is minified or generated code, not something a person wrote.
MAX_LINE_LENGTH = 1000
# Decoding with replacement characters is fine for a few stray bytes (a Latin-1 accent),
# not for a binary blob. Both limits must be exceeded to call a file binary.
MAX_REPLACEMENT_RATIO = 0.05
MAX_REPLACEMENTS = 8

IGNORED_DIRS = frozenset(
    {
        ".git",
        "node_modules",
        "vendor",
        "dist",
        "build",
        "__pycache__",
        ".venv",
        "venv",
        ".next",
        ".tox",
        ".mypy_cache",
        ".pytest_cache",
    }
)
LOCKFILES = frozenset(
    {
        "package-lock.json",
        "npm-shrinkwrap.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "bun.lockb",
        "poetry.lock",
        "uv.lock",
        "pdm.lock",
        "Pipfile.lock",
        "Cargo.lock",
        "go.sum",
        "composer.lock",
        "Gemfile.lock",
    }
)
MINIFIED_SUFFIXES = (".min.js", ".min.mjs", ".min.css", ".bundle.js", ".js.map", ".css.map")


class SkipReason(StrEnum):
    IGNORED_DIR = "ignored_dir"
    LOCKFILE = "lockfile"
    MINIFIED = "minified"
    BINARY = "binary"
    TOO_LARGE = "too_large"
    UNREADABLE = "unreadable"


@dataclass(frozen=True)
class SourceText:
    path: str  # relative to the repo root, always with forward slashes
    text: str  # line endings normalised to "\n"
    size: int  # bytes on disk
    loc: int


@dataclass
class FilterStats:
    kept: int = 0
    skipped: Counter[SkipReason] = field(default_factory=Counter)


def count_lines(text: str) -> int:
    """Number of lines as an editor counts them. "" is 0, "a\\nb\\n" and "a\\nb" are 2."""
    if not text:
        return 0
    return text.count("\n") + (0 if text.endswith("\n") else 1)


def split_lines(text: str) -> list[str]:
    """Lines without their newline. Index i is line i + 1. Only "\\n" separates lines.

    str.splitlines would also split on form feeds and Unicode separators, which would
    shift every later line number away from what an editor shows.
    """
    if not text:
        return []
    lines = text.split("\n")
    if text.endswith("\n"):
        lines.pop()
    return lines


def classify_path(relative: PurePosixPath) -> SkipReason | None:
    """Skip decision that needs only the path."""
    if any(part in IGNORED_DIRS for part in relative.parts[:-1]):
        return SkipReason.IGNORED_DIR
    name = relative.name
    if name in LOCKFILES:
        return SkipReason.LOCKFILE
    if name.endswith(MINIFIED_SUFFIXES):
        return SkipReason.MINIFIED
    return None


def decode(raw: bytes) -> str | None:
    """Text from bytes, or None if this is not text. Never raises."""
    if b"\x00" in raw[:BINARY_SNIFF_BYTES]:
        return None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("utf-8", errors="replace")
        bad = text.count("\ufffd")
        if bad > MAX_REPLACEMENTS and bad > MAX_REPLACEMENT_RATIO * len(text):
            return None
    return text.replace("\r\n", "\n").replace("\r", "\n")


def read_source(absolute: Path, relative: PurePosixPath) -> SourceText | SkipReason:
    """Apply every filter to one file."""
    reason = classify_path(relative)
    if reason is not None:
        return reason
    try:
        if absolute.is_symlink() or not absolute.is_file():
            return SkipReason.UNREADABLE
        size = absolute.stat().st_size
        if size > MAX_FILE_BYTES:
            return SkipReason.TOO_LARGE
        raw = absolute.read_bytes()
    except OSError:
        return SkipReason.UNREADABLE
    text = decode(raw)
    if text is None:
        return SkipReason.BINARY
    if any(len(line) > MAX_LINE_LENGTH for line in split_lines(text)):
        return SkipReason.MINIFIED
    return SourceText(path=relative.as_posix(), text=text, size=size, loc=count_lines(text))


def iter_source_files(root: Path, stats: FilterStats | None = None) -> Iterator[SourceText]:
    """Yield the indexable files under `root`, one at a time, in a stable order.

    Only one file is in memory at once, so callers can stream a whole repository.
    """
    stats = stats if stats is not None else FilterStats()
    for current, dirs, names in os.walk(root, followlinks=False):
        # Prune in place so ignored folders are never entered.
        dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS)
        for name in sorted(names):
            absolute = Path(current) / name
            relative = PurePosixPath(absolute.relative_to(root).as_posix())
            result = read_source(absolute, relative)
            if isinstance(result, SkipReason):
                stats.skipped[result] += 1
                continue
            stats.kept += 1
            yield result
    if stats.skipped:
        logger.info("files filtered", extra={"kept": stats.kept, "skipped": dict(stats.skipped)})
