"""File-level dependency edges from import statements.

Two steps, so a whole repository never has to be in memory:
1. `extract_imports` reads one parsed file and returns small `ImportRef` values.
2. `resolve_imports` turns them into edges once every file path in the repo is known.

Unresolved relative imports are skipped, not errors. Anything absolute that does not point
at a file of the repo becomes an external package. Imports are only read, never executed.
"""

import posixpath
import re
from collections.abc import Iterable
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from tree_sitter import Node, Query, QueryCursor, Tree

from app.services.languages import get_language, grammar_for_path
from app.services.parser import parse_text

QUERY_DIR = Path(__file__).parent / "queries" / "imports"

JS_RESOLVE_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".json")
JS_INDEX_NAMES = tuple(f"index{ext}" for ext in JS_RESOLVE_EXTENSIONS)
JS_TO_TS = {".js": (".ts", ".tsx"), ".jsx": (".tsx",), ".mjs": (".mts",), ".cjs": (".cts",)}
# Path aliases from tsconfig or bundlers. We cannot resolve them, and they are not packages.
JS_ALIAS_PREFIXES = ("@/", "~/", "#", "$")


@dataclass(frozen=True)
class ImportRef:
    spec: str  # module path as written: "a.b", "./x", "com.acme.Foo"
    level: int = 0  # Python relative imports: number of leading dots
    names: tuple[str, ...] = ()  # Python `from spec import names`


@dataclass(frozen=True)
class Edge:
    """Exactly one of the two is set."""

    target_path: str | None = None
    external_pkg: str | None = None


class PathIndex:
    """Everything resolution needs to know about the files of one repository."""

    def __init__(self, paths: Iterable[str]) -> None:
        self.paths = frozenset(paths)
        self.java_by_name: dict[str, list[str]] = {}
        for path in self.paths:
            if path.endswith(".java"):
                self.java_by_name.setdefault(posixpath.basename(path), []).append(path)


# ---- extraction ------------------------------------------------------------------------


@cache
def _import_query(grammar: str) -> Query:
    name = "typescript" if grammar == "tsx" else grammar
    source = (QUERY_DIR / f"{name}.scm").read_text(encoding="utf-8")
    return Query(get_language(grammar), source)


def _text(node: Node | None) -> str:
    return node.text.decode("utf-8", errors="replace") if node is not None and node.text else ""


def extract_imports(path: str, text: str, tree: Tree | None = None) -> list[ImportRef]:
    """Import references in one file. Empty for languages we do not parse."""
    grammar = grammar_for_path(path)
    if grammar is None:
        return []
    tree = tree or parse_text(grammar, text)
    if tree is None:
        return []

    refs: list[ImportRef] = []
    for _, captures in QueryCursor(_import_query(grammar)).matches(tree.root_node):
        for node in captures.get("import", []):
            refs.extend(_python_import(node) if grammar == "python" else _java_import(node))
        for node in captures.get("import_from", []):
            refs.extend(_python_import_from(node))
        for node in captures.get("module", []):
            spec = _text(node)
            if grammar == "go":
                spec = spec.strip('"`')
            if spec:
                refs.append(ImportRef(spec))
    return list(dict.fromkeys(refs))  # Keep the order, drop repeats.


def _python_import(node: Node) -> list[ImportRef]:
    refs = []
    for child in node.children_by_field_name("name"):
        target = child.child_by_field_name("name") if child.type == "aliased_import" else child
        spec = _text(target)
        if spec:
            refs.append(ImportRef(spec))
    return refs


def _python_import_from(node: Node) -> list[ImportRef]:
    module = node.child_by_field_name("module_name")
    if module is None:
        return []
    level = 0
    spec = ""
    if module.type == "relative_import":
        prefix = next((c for c in module.children if c.type == "import_prefix"), None)
        level = _text(prefix).count(".")
        spec = _text(next((c for c in module.children if c.type == "dotted_name"), None))
    else:
        spec = _text(module)
    names = []
    for child in node.children_by_field_name("name"):
        target = child.child_by_field_name("name") if child.type == "aliased_import" else child
        name = _text(target)
        if name:
            names.append(name)
    return [ImportRef(spec, level, tuple(names))]


_JAVA_IMPORT = re.compile(r"^\s*import\s+(?:static\s+)?([\w.]+(?:\.\*)?)\s*;?\s*$")


def _java_import(node: Node) -> list[ImportRef]:
    match = _JAVA_IMPORT.match(_text(node))
    return [ImportRef(match.group(1))] if match else []


# ---- resolution ------------------------------------------------------------------------


def resolve_imports(path: str, refs: Iterable[ImportRef], index: PathIndex) -> list[Edge]:
    """Edges from file `path`, deduplicated, without self-edges."""
    grammar = grammar_for_path(path)
    edges: dict[Edge, None] = {}
    for ref in refs:
        if grammar == "python":
            found = _resolve_python(path, ref, index)
        elif grammar in ("javascript", "typescript", "tsx"):
            found = _resolve_js(path, ref, index)
        elif grammar == "java":
            found = _resolve_java(ref, index)
        else:
            found = _resolve_go(ref)
        for edge in found:
            if edge.target_path != path:
                edges[edge] = None
    return list(edges)


def _first_existing(candidates: Iterable[str], index: PathIndex) -> str | None:
    return next((c for c in candidates if c in index.paths), None)


def _join(*parts: str) -> str:
    return "/".join(p for p in parts if p)


# Python


def _python_module_files(base: str, dotted: str) -> list[str]:
    folder = _join(base, dotted.replace(".", "/"))
    return [f"{folder}.py", f"{folder}/__init__.py"]


def _python_roots(path: str) -> list[str]:
    """Folders `import a.b` may start from: the file's own folders, the repo root, `src`."""
    roots: list[str] = []
    folder = posixpath.dirname(path)
    while True:
        roots.append(folder)
        roots.append(_join(folder, "src"))
        if not folder:
            break
        folder = posixpath.dirname(folder)
    return roots  # Nearest first.


def _resolve_python(path: str, ref: ImportRef, index: PathIndex) -> list[Edge]:
    if ref.level:
        return _resolve_python_relative(path, ref, index)

    segments = ref.spec.split(".")
    for root in _python_roots(path):
        found: list[Edge] = []
        # `import a.b.c` may name an attribute of module a.b, so try shorter prefixes too.
        module: str | None = None
        for length in range(len(segments), 0, -1):
            dotted = ".".join(segments[:length])
            module = _first_existing(_python_module_files(root, dotted), index)
            if module is not None:
                break
        # `from pkg import sub` may import a submodule, even of a folder with no __init__.py.
        submodules = [
            _first_existing(_python_module_files(root, f"{ref.spec}.{name}"), index)
            for name in ref.names
        ]
        # If every imported name is a submodule, the package file itself is not a dependency.
        only_submodules = bool(ref.names) and all(submodules)
        if module is not None and not only_submodules:
            found.append(Edge(target_path=module))
        found.extend(Edge(target_path=sub) for sub in submodules if sub)
        if found:
            return found
    return [Edge(external_pkg=ref.spec.split(".")[0])]


def _resolve_python_relative(path: str, ref: ImportRef, index: PathIndex) -> list[Edge]:
    base = posixpath.dirname(path)
    for _ in range(ref.level - 1):
        if not base:
            return []  # Goes above the repository root.
        base = posixpath.dirname(base)

    found: list[Edge] = []
    if ref.spec:
        module = _first_existing(_python_module_files(base, ref.spec), index)
        if module is not None:
            found.append(Edge(target_path=module))
            folder = _join(base, ref.spec.replace(".", "/"))
            for name in ref.names:
                sub = _first_existing(_python_module_files(folder, name), index)
                if sub is not None:
                    found.append(Edge(target_path=sub))
        return found
    # `from . import a, b`: each name is a module of the package, or the package itself.
    for name in ref.names:
        sub = _first_existing(_python_module_files(base, name), index)
        if sub is not None:
            found.append(Edge(target_path=sub))
    if not found:
        package = _join(base, "__init__.py")
        if package in index.paths:
            found.append(Edge(target_path=package))
    return found


# JavaScript and TypeScript


def _resolve_js(path: str, ref: ImportRef, index: PathIndex) -> list[Edge]:
    spec = ref.spec
    if spec.startswith("."):
        base = posixpath.normpath(posixpath.join(posixpath.dirname(path), spec))
        if base == ".":
            base = ""
        if base.startswith(".."):
            return []  # Outside the repository.
        target = _first_existing(_js_candidates(base, spec), index)
        return [Edge(target_path=target)] if target else []
    if spec.startswith(JS_ALIAS_PREFIXES) or spec.startswith(("/", "http:", "https:", "data:")):
        return []
    return [Edge(external_pkg=_js_package_name(spec))]


def _js_candidates(base: str, spec: str) -> list[str]:
    candidates = [base] if base else []
    if base:
        candidates += [base + ext for ext in JS_RESOLVE_EXTENSIONS]
        stem, ext = posixpath.splitext(base)
        # TypeScript ESM code imports "./x.js" and means x.ts.
        candidates += [stem + alt for alt in JS_TO_TS.get(ext, ())]
    candidates += [_join(base, name) for name in JS_INDEX_NAMES]
    if spec.endswith("/"):
        candidates = [c for c in candidates if c != base]
    return candidates


def _js_package_name(spec: str) -> str:
    spec = spec.removeprefix("node:")
    parts = spec.split("/")
    return "/".join(parts[:2]) if spec.startswith("@") and len(parts) > 1 else parts[0]


# Java


def _resolve_java(ref: ImportRef, index: PathIndex) -> list[Edge]:
    parts = ref.spec.removesuffix(".*").split(".")
    if not ref.spec.endswith(".*"):
        # `import static a.b.C.method` names a member: try shorter and shorter prefixes.
        for length in range(len(parts), 1, -1):
            wanted = "/".join(parts[:length]) + ".java"
            matches = [
                p
                for p in index.java_by_name.get(posixpath.basename(wanted), [])
                if p == wanted or p.endswith("/" + wanted)
            ]
            if matches:
                return [Edge(target_path=min(matches, key=len))]
    return [Edge(external_pkg=".".join(parts[:2]))]


# Go


def _resolve_go(ref: ImportRef) -> list[Edge]:
    # Resolving module-local packages needs go.mod; every Go import is external for now.
    parts = ref.spec.split("/")
    first_has_domain = "." in parts[0]
    name = "/".join(parts[:3]) if first_has_domain else ref.spec
    return [Edge(external_pkg=name)]
