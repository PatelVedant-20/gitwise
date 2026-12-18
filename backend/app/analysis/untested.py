"""Source folders with no matching tests. A heuristic on file names, not on coverage.

A folder counts as tested when a test file sits in it (or in its tests/ subfolder), or when
a test file is named after one of its source files (`test_service.py` or `service.test.ts`
for `service.py`), wherever the tests live. One covered file covers its folder.
"""

import re
from collections import defaultdict
from collections.abc import Iterable
from pathlib import PurePosixPath

from app.schemas.analysis import UntestedFolder

MAX_FOLDERS = 50
ROOT = "(root)"

TESTED_LANGUAGES = {"python", "javascript", "typescript", "go", "java"}
TEST_DIRS = {"test", "tests", "__tests__", "spec", "specs", "e2e"}
# Folders of code nobody is expected to write unit tests for.
SKIPPED_DIRS = {
    "docs",
    "doc",
    "examples",
    "example",
    "samples",
    "scripts",
    "migrations",
    "alembic",
    "fixtures",
    "benchmarks",
    "vendor",
    "node_modules",
}
_TEST_FILE = re.compile(
    r"""(?ix)
    ^(?:test_.+\.py | .+_test\.(?:py|go) | conftest\.py | .+\.(?:test|spec)\.[cm]?[jt]sx?)$
    """
)
# Java names are CamelCase: UserServiceTest.java and TestUserService.java, but not Latest.java.
_JAVA_TEST_FILE = re.compile(r"^(?:.*[a-z0-9]Tests?|Test[A-Z].*)\.java$")
_NOT_SOURCE = re.compile(
    r"""(?ix)^(?:__init__\.py | setup\.py | manage\.py | .+\.d\.ts | .+\.config\.[cm]?[jt]s
      | .+\.stories\.[jt]sx? )$"""
)


def is_test_path(path: str) -> bool:
    pure = PurePosixPath(path)
    return any(part in TEST_DIRS for part in pure.parts[:-1]) or bool(
        _TEST_FILE.match(pure.name) or _JAVA_TEST_FILE.match(pure.name)
    )


def _subject(filename: str) -> str:
    """What a file is about, so a test and its subject share a key.

    `test_user_service.py`, `user_service_test.go`, `user-service.spec.ts` and
    `UserServiceTest.java` all give `userservice`, as does `user_service.py`.
    """
    stem = filename.split(".")[0]  # service.test.ts -> service
    if stem.lower().startswith("test_"):
        stem = stem[5:]
    elif stem.lower().endswith(("_test", "_tests")):
        stem = stem.rsplit("_", 1)[0]
    elif re.search(r"[a-z0-9]Tests?$", stem):  # CamelCase: UserServiceTest
        stem = re.sub(r"Tests?$", "", stem)
    elif re.match(r"Test[A-Z]", stem):  # TestUserService
        stem = stem[4:]
    return re.sub(r"[^a-z0-9]", "", stem.lower())


def _folder_of(path: str) -> str:
    return str(PurePosixPath(path).parent) if "/" in path else ROOT


def _folder_without_test_dirs(path: str) -> str:
    parts = list(PurePosixPath(path).parts[:-1])
    while parts and parts[-1] in TEST_DIRS:
        parts.pop()
    return "/".join(parts) or ROOT


def find_untested_folders(files: Iterable[tuple[str, str | None, int]]) -> list[UntestedFolder]:
    """`files` are (path, language, loc). Returns the uncovered folders, largest first."""
    sources: dict[str, list[tuple[str, int]]] = defaultdict(list)  # folder -> (path, loc)
    test_folders: set[str] = set()
    test_subjects: set[str] = set()
    for path, language, loc in files:
        if is_test_path(path):
            if language in TESTED_LANGUAGES:
                test_folders.add(_folder_without_test_dirs(path))
                test_subjects.add(_subject(PurePosixPath(path).name))
            continue
        name = PurePosixPath(path).name
        parts = PurePosixPath(path).parts[:-1]
        if (
            language not in TESTED_LANGUAGES
            or loc <= 0
            or _NOT_SOURCE.match(name)
            or any(part in SKIPPED_DIRS for part in parts)
        ):
            continue
        sources[_folder_of(path)].append((path, loc))

    result = []
    for folder, items in sources.items():
        covered = folder in test_folders or any(
            _subject(PurePosixPath(path).name) in test_subjects for path, _ in items
        )
        if not covered:
            result.append(
                UntestedFolder(
                    folder=folder,
                    source_files=len(items),
                    loc=sum(loc for _, loc in items),
                )
            )
    result.sort(key=lambda f: (-f.loc, f.folder))
    return result[:MAX_FOLDERS]
