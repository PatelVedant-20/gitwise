"""Which language a file is, and the tree-sitter grammar that parses it.

Grammars come from tree-sitter-language-pack, pinned below 1.0 because later versions
download grammars (native code) from the network at first use. See ADR-0009.
"""

from functools import cache
from pathlib import PurePosixPath

from tree_sitter import Language, Parser
from tree_sitter_language_pack import get_language as _get_language

# Grammars we parse. "tsx" is its own grammar but is reported as TypeScript.
GRAMMAR_BY_EXTENSION: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".js": "javascript",  # The JavaScript grammar also covers JSX.
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "tsx",
    ".go": "go",
    ".java": "java",
}
LANGUAGE_BY_GRAMMAR: dict[str, str] = {
    "python": "python",
    "javascript": "javascript",
    "typescript": "typescript",
    "tsx": "typescript",
    "go": "go",
    "java": "java",
}
# Files we index as text but do not parse. Only used for the language label.
TEXT_LANGUAGES: dict[str, str] = {
    ".md": "markdown",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".html": "html",
    ".css": "css",
    ".scss": "scss",
    ".sh": "shell",
    ".sql": "sql",
    ".rs": "rust",
    ".rb": "ruby",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".hpp": "cpp",
    ".cs": "csharp",
    ".kt": "kotlin",
    ".swift": "swift",
    ".php": "php",
    ".txt": "text",
}


def grammar_for_path(path: str) -> str | None:
    """The tree-sitter grammar name for a file, or None if we do not parse it."""
    return GRAMMAR_BY_EXTENSION.get(PurePosixPath(path).suffix.lower())


def language_for_path(path: str) -> str | None:
    """A label for the file's language, stored on file_nodes.language."""
    grammar = grammar_for_path(path)
    if grammar is not None:
        return LANGUAGE_BY_GRAMMAR[grammar]
    return TEXT_LANGUAGES.get(PurePosixPath(path).suffix.lower())


@cache
def get_language(grammar: str) -> Language:
    # Raises LookupError for a name the pack does not know.
    return _get_language(grammar)  # type: ignore[arg-type]


@cache
def get_parser(grammar: str) -> Parser:
    """A parser for `grammar`, reused for the life of the process.

    A Parser is not safe to use from two threads at once. Each worker process runs one
    task at a time, so sharing it here is fine.
    """
    return Parser(get_language(grammar))
