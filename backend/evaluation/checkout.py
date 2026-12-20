"""The files of a pinned checkout, so citations can be checked against the real repository."""

from pathlib import Path

from app.services.prompts import IncludedChunk

SKIPPED_DIRECTORIES = {".git"}


def read_tree(root: Path) -> dict[str, int]:
    """Every readable text file under `root` (POSIX path from the root) and its line count.

    Files that are not UTF-8 text are left out: nothing can be cited in them.
    """
    files: dict[str, int] = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if SKIPPED_DIRECTORIES.intersection(relative.parts):
            continue
        if path.is_symlink() or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        files[relative.as_posix()] = len(text.splitlines())
    return files


def as_shown(files: dict[str, int]) -> list[IncludedChunk]:
    """Each file as one fully shown range, which is what the app's citation checker accepts
    a citation against. A citation is then valid exactly when its path is a file of the
    checkout and its lines are inside it."""
    return [
        IncludedChunk(chunk_id=0, path=path, start_line=1, end_line=lines)
        for path, lines in files.items()
        if lines > 0
    ]
