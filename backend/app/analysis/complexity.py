"""Cyclomatic complexity per file, measured with lizard.

lizard only tokenises the text. Nothing from the repository is imported or executed.
"""

import contextlib
import io
import logging
from dataclasses import dataclass
from pathlib import PurePosixPath

import lizard

from app.services.languages import GRAMMAR_BY_EXTENSION

logger = logging.getLogger("app.complexity")

# A function is flagged when its complexity is OVER this, a file when it has MORE lines.
FUNCTION_CCN_LIMIT = 15
FILE_LINES_LIMIT = 500

COMPLEX_FUNCTION = "complex_function"
LARGE_FILE = "large_file"

# The extension lizard should treat each of our parsed files as.
_LIZARD_EXTENSION: dict[str, str] = {
    ".py": "py",
    ".pyi": "py",
    ".js": "js",
    ".mjs": "js",
    ".cjs": "js",
    ".jsx": "jsx",
    ".ts": "ts",
    ".mts": "ts",
    ".cts": "ts",
    ".tsx": "tsx",
    ".go": "go",
    ".java": "java",
}
assert set(_LIZARD_EXTENSION) == set(GRAMMAR_BY_EXTENSION)  # One list of languages, not two.


@dataclass(frozen=True)
class FunctionMetric:
    name: str
    ccn: int
    start_line: int  # 1-based, inclusive, like chunks
    end_line: int


@dataclass(frozen=True)
class FileMetrics:
    # None when the language is not measured. 0 means measured, with no functions.
    max_ccn: int | None
    functions: tuple[FunctionMetric, ...] = ()


def measure_file(path: str, text: str) -> FileMetrics:
    """Complexity of every function in a file. Never raises: a bad file is just unmeasured."""
    extension = _LIZARD_EXTENSION.get(PurePosixPath(path).suffix.lower())
    if extension is None:
        return FileMetrics(max_ccn=None)
    try:
        # lizard prints a notice to stdout for input it cannot process. Keep it out of the logs.
        with contextlib.redirect_stdout(io.StringIO()):
            info = lizard.analyze_file.analyze_source_code(f"file.{extension}", text)
    except Exception:
        logger.warning("complexity analysis failed", extra={"path": path}, exc_info=True)
        return FileMetrics(max_ccn=None)
    functions = tuple(
        FunctionMetric(f.name, f.cyclomatic_complexity, f.start_line, f.end_line)
        for f in info.function_list
    )
    return FileMetrics(max_ccn=max((f.ccn for f in functions), default=0), functions=functions)


def flag_reasons(max_ccn: int | None, loc: int) -> list[str]:
    reasons = []
    if max_ccn is not None and max_ccn > FUNCTION_CCN_LIMIT:
        reasons.append(COMPLEX_FUNCTION)
    if loc > FILE_LINES_LIMIT:
        reasons.append(LARGE_FILE)
    return reasons
