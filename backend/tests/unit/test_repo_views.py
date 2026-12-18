"""Tree, file text and graph building: pure functions with known answers."""

import pytest

from app.analysis.file_text import (
    MAX_PATH_LENGTH,
    InvalidPath,
    clip,
    reconstruct_lines,
    validate_repo_path,
)
from app.analysis.graph_view import GraphFile, GraphImport, build_graph, folder_of
from app.analysis.repo_tree import MAX_DEPTH, TreeFile, build_tree
from app.services.filters import decode, split_lines
from app.services.parser import chunk_file, uncovered_lines
from tests.sample_repo import FIXTURE_DIR, build_sample_repo

# ---- tree ------------------------------------------------------------------------------


def f(
    path: str, loc: int = 10, ccn: int | None = None, language: str | None = "python"
) -> TreeFile:
    return TreeFile(path, language, loc, ccn, None)


def test_tree_structure_order_and_totals() -> None:
    root = build_tree(
        [
            f("README.md", 4, None, "markdown"),
            f("app/service.py", 64, 23),
            f("app/utils.py", 25, 1),
            f("app/__init__.py", 0, 0),
            f("web/components/Button.tsx", 7, 1, "typescript"),
            f("web/api.ts", 18, 1, "typescript"),
            f("Zed.py", 1, None),
        ]
    )
    assert (root.path, root.kind, root.loc) == ("", "dir", 4 + 64 + 25 + 7 + 18 + 1)
    # Folders first, then files; each group by name, ignoring case.
    assert [(c.name, c.kind) for c in root.children] == [
        ("app", "dir"),
        ("web", "dir"),
        ("README.md", "file"),
        ("Zed.py", "file"),
    ]
    app, web = root.children[0], root.children[1]
    assert [c.name for c in app.children] == ["__init__.py", "service.py", "utils.py"]
    assert (app.loc, app.complexity) == (89, 23)  # Highest below, not a sum
    assert [(c.name, c.kind) for c in web.children] == [("components", "dir"), ("api.ts", "file")]
    assert web.loc == 25 and web.children[0].path == "web/components"
    button = web.children[0].children[0]
    assert (button.path, button.language, button.loc, button.complexity) == (
        "web/components/Button.tsx",
        "typescript",
        7,
        1,
    )


def test_empty_tree_and_unmeasured_folders() -> None:
    root = build_tree([])
    assert (root.loc, root.children, root.complexity) == (0, [], None)
    only_docs = build_tree([f("docs/a.md", 5, None, "markdown")])
    assert only_docs.children[0].complexity is None


def test_every_file_appears_exactly_once() -> None:
    paths = [f"d{i % 7}/e{i % 3}/f{i}.py" for i in range(200)] + ["top.py"]
    root = build_tree(f(p) for p in paths)

    def walk(node):  # type: ignore[no-untyped-def]
        for child in node.children:
            if child.kind == "file":
                yield child.path
            else:
                yield from walk(child)

    assert sorted(walk(root)) == sorted(paths)
    assert root.loc == 10 * len(paths)


def test_a_very_deep_path_is_folded_not_nested_forever() -> None:
    deep = "/".join(f"d{i}" for i in range(MAX_DEPTH + 40)) + "/file.py"
    root = build_tree([f(deep, 3)])
    node, levels = root, 0
    while node.children and node.children[0].kind == "dir":
        node, levels = node.children[0], levels + 1
    assert levels == MAX_DEPTH
    [leaf] = node.children
    assert leaf.path == deep and leaf.name.endswith("file.py") and "/" in leaf.name
    assert root.model_dump_json()  # Serialises without hitting a recursion limit


def test_the_tree_is_deterministic() -> None:
    files = [f(p) for p in ["b/x.py", "a/y.py", "a/x.py", "c.py", "B/z.py"]]
    assert build_tree(files) == build_tree(list(reversed(files)))


# ---- paths -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "a.py",
        "app/service.py",
        "web/components/Button.tsx",
        ".github/workflows/ci.yml",
        "a b/c d.py",
        "dir/.hidden",
        "dir/..foo",
        "dir/foo..",
        "ünï/cødé.py",
        "x" * 100 + "/y.py",
    ],
)
def test_valid_paths_are_returned_unchanged(path: str) -> None:
    assert validate_repo_path(path) == path


@pytest.mark.parametrize(
    "path",
    [
        "",
        "/etc/passwd",
        "../secret",
        "a/../../secret",
        "a/..",
        "..",
        ".",
        "./a.py",
        "a/./b.py",
        "a//b.py",
        "a/",
        "a\\b.py",
        "..\\..\\windows",
        "C:/Windows/system.ini",
        "c:relative",
        "a:b/c.py",  # Looks like a Windows drive, so it is refused
        "a\x00b.py",
        "a\nb.py",
        "a\tb.py",
        "a\x7fb",
        "x" * (MAX_PATH_LENGTH + 1),
    ],
)
def test_unsafe_paths_are_rejected(path: str) -> None:
    with pytest.raises(InvalidPath):
        validate_repo_path(path)


def test_the_longest_allowed_path() -> None:
    assert validate_repo_path("a/" + "x" * (MAX_PATH_LENGTH - 2)) is not None


# ---- file text -------------------------------------------------------------------------


def sample_text(path: str) -> str:
    return (FIXTURE_DIR / path).read_text(encoding="utf-8")


def rebuild(path: str, text: str) -> str:
    lines = split_lines(text)
    chunks = chunk_file(path, text)
    parts = [(c.start_line, c.end_line, c.content) for c in chunks]
    return "\n".join(reconstruct_lines(parts, uncovered_lines(text, chunks), len(lines)))


def normalized(text: str) -> str:
    """What the endpoint promises: whitespace-only lines come back empty."""
    return "\n".join("" if not line.strip() else line for line in split_lines(text))


@pytest.mark.parametrize(
    "path",
    [
        "app/service.py",
        "app/models.py",
        "app/utils.py",
        "app/main.py",
        "web/api.ts",
        "web/render.ts",
        "web/components/Button.tsx",
        "web/format.ts",
        "web/index.ts",
        "README.md",
        "package.json",
        "pyproject.toml",
    ],
)
def test_rebuilding_a_sample_file_gives_back_the_text(path: str) -> None:
    text = sample_text(path).replace("\r\n", "\n")
    assert rebuild(path, text) == normalized(text)


def test_rebuilding_the_generated_files(tmp_path) -> None:  # type: ignore[no-untyped-def]
    root = build_sample_repo(tmp_path / "r")
    for rel in ["app/tables.py", "app/settings_dev.py"]:
        text = (root / rel).read_text()
        assert rebuild(rel, text) == normalized(text)


@pytest.mark.parametrize(
    "text",
    [
        "x = 1\n\n\n\ndef f():\n    pass\n\n\n\n# trailing comment\n\n\n",
        "def f(:\n  if\n\nclass\n   \n\t\ndef g(): pass\n",
        "   \n\n   indented = 1   \n\n\n",
        "\n\n\ndef f():\n    pass",
        "class A:\n\n    def a(self):\n        pass\n\n\n    def b(self):\n        pass\n",
        "line\n" * 5000,
        "def f():\n" + "".join(f"    x{i} = {i}\n" for i in range(3000)),
    ],
)
def test_rebuilding_awkward_python(text: str) -> None:
    assert rebuild("x.py", text) == normalized(text)


def test_rebuilding_text_windows_and_other_languages() -> None:
    plain = "\n".join(f"line {i}" if i % 7 else "" for i in range(400))
    assert rebuild("notes.txt", plain) == normalized(plain)
    ts = "export const a = 1;\n\n\n// c\nexport function f() {\n  return 1;\n}\n\nconst z = 2;\n"
    assert rebuild("x.ts", ts) == normalized(ts)
    go = 'package main\n\nimport "fmt"\n\nfunc main() {\n\tfmt.Println(1)\n}\n'
    assert rebuild("main.go", go) == normalized(go)
    java = "class A {\n  int f() { return 1; }\n\n  int g() { return 2; }\n}\n"
    assert rebuild("A.java", java) == normalized(java)


def test_rebuilding_with_crlf_input() -> None:
    # Ingestion normalizes line endings before it chunks, so do the same here.
    text = decode(b"def f():\r\n    return 1\r\n\r\n\r\nx = 2\r\n")
    assert text is not None and "\r" not in text
    assert rebuild("x.py", text) == normalized(text)


def test_the_closing_brace_that_chunks_leave_out_is_restored() -> None:
    """The reason uncovered lines are stored: a class's last `}` belongs to no chunk."""
    text = (FIXTURE_DIR / "web/api.ts").read_text(encoding="utf-8")
    chunks = chunk_file("web/api.ts", text)
    assert uncovered_lines(text, chunks) == [(18, "}")]
    parts = [(c.start_line, c.end_line, c.content) for c in chunks]
    without = reconstruct_lines(parts, [], 18)
    assert without[-1] == ""  # Chunks alone lose it
    assert reconstruct_lines(parts, uncovered_lines(text, chunks), 18)[-1] == "}"


def test_reconstruct_ignores_out_of_range_lines_and_empty_input() -> None:
    assert reconstruct_lines([], [], 3) == ["", "", ""]
    assert reconstruct_lines([], [], 0) == []
    assert reconstruct_lines([(2, 4, "a\nb\nc")], [], 3) == ["", "a", "b"]  # Past `loc` is cut
    assert reconstruct_lines([(1, 2, "a\nb"), (2, 3, "b\nc")], [], 3) == ["a", "b", "c"]
    assert reconstruct_lines([], [(2, "}"), (0, "x"), (9, "y")], 3) == ["", "}", ""]
    assert reconstruct_lines([(1, 2, "a\n   ")], [(3, "\t")], 3) == ["a", "", ""]  # Whitespace


def test_clip() -> None:
    assert clip(["abc", "def"], 100) == ("abc\ndef", False)
    assert clip(["abc", "def", "ghi"], 8) == ("abc\ndef", True)
    assert clip(["abc"], 3) == ("", True)  # The first line alone does not fit
    assert clip([], 10) == ("", False)
    assert clip(["a" * 10] * 3, 1000) == ("\n".join(["a" * 10] * 3), False)


# ---- graph -----------------------------------------------------------------------------


FILES = [
    GraphFile("README.md", "markdown", 4, None),
    GraphFile("app/__init__.py", "python", 0, 0),
    GraphFile("app/main.py", "python", 13, 1),
    GraphFile("app/models.py", "python", 23, 2),
    GraphFile("app/service.py", "python", 64, 23),
    GraphFile("app/utils.py", "python", 25, 1),
    GraphFile("web/a.ts", "typescript", 3, 1),
    GraphFile("web/b.ts", "typescript", 3, 1),
    GraphFile("web/api.ts", "typescript", 18, 1),
    GraphFile("web/components/Button.tsx", "typescript", 7, 1),
    GraphFile("web/format.ts", "typescript", 5, 1),
]
IMPORTS = [
    GraphImport("app/main.py", "app/service.py", None),
    GraphImport("app/main.py", "app/utils.py", None),
    GraphImport("app/main.py", None, "sys"),
    GraphImport("app/models.py", "app/service.py", None),
    GraphImport("app/service.py", "app/models.py", None),
    GraphImport("app/service.py", "app/utils.py", None),
    GraphImport("app/utils.py", None, "requests"),
    GraphImport("web/a.ts", "web/b.ts", None),
    GraphImport("web/b.ts", "web/a.ts", None),
    GraphImport("web/api.ts", "web/format.ts", None),
    GraphImport("web/api.ts", None, "axios"),
    GraphImport("web/components/Button.tsx", "web/format.ts", None),
    GraphImport("web/components/Button.tsx", None, "react"),
    GraphImport("ghost/x.py", "app/utils.py", None),  # From a folder that has no files
    GraphImport("app/main.py", "ghost/y.py", None),  # Into a folder that has no files
]


def edge_set(graph) -> set[tuple[str, str, int, bool]]:  # type: ignore[no-untyped-def]
    return {(e.source, e.target, e.weight, e.mutual) for e in graph.edges}


def test_folder_of() -> None:
    assert folder_of("README.md", 1) == "(root)"
    assert folder_of("app/a.py", 1) == "app"
    assert folder_of("web/components/Button.tsx", 1) == "web"
    assert folder_of("web/components/Button.tsx", 2) == "web/components"
    assert folder_of("web/components/Button.tsx", 5) == "web/components"


def test_folder_level_graph() -> None:
    graph = build_graph(FILES, IMPORTS)
    nodes = {n.id: n for n in graph.nodes}
    assert sorted(nodes) == ["folder:(root)", "folder:app", "folder:web"]
    app = nodes["folder:app"]
    assert (app.kind, app.label, app.path, app.files, app.loc, app.max_ccn) == (
        "folder",
        "app",
        "app",
        5,
        125,
        23,
    )
    assert app.internal_edges == 5  # main->service, main->utils, models<->service, service->utils
    assert nodes["folder:web"].internal_edges == 4 and nodes["folder:web"].files == 5
    assert nodes["folder:(root)"].files == 1 and nodes["folder:(root)"].max_ccn is None
    assert graph.edges == []  # Nothing crosses folders, and the ghost folders are ignored
    assert (graph.depth, graph.expanded, graph.truncated) == (1, [], False)


def test_crossing_edges_are_counted_and_cycles_marked() -> None:
    files = [*FILES, GraphFile("web/index.ts", "typescript", 9, 1)]
    imports = [*IMPORTS, GraphImport("web/index.ts", "app/utils.py", None)]
    graph = build_graph(files, imports)
    assert edge_set(graph) == {("folder:web", "folder:app", 1, False)}
    cyc = build_graph(
        files,
        [
            *imports,
            GraphImport("app/utils.py", "web/format.ts", None),
            GraphImport("app/main.py", "web/format.ts", None),
        ],
    )
    assert edge_set(cyc) == {
        ("folder:app", "folder:web", 2, True),
        ("folder:web", "folder:app", 1, True),
    }


def test_depth_two_splits_nested_folders() -> None:
    graph = build_graph(FILES, IMPORTS, depth=2)
    ids = sorted(n.id for n in graph.nodes)
    assert ids == ["folder:(root)", "folder:app", "folder:web", "folder:web/components"]
    assert edge_set(graph) == {("folder:web/components", "folder:web", 1, False)}


def test_expanding_a_folder_shows_its_files() -> None:
    graph = build_graph(FILES, IMPORTS, expand=["web"])
    ids = sorted(n.id for n in graph.nodes)
    assert ids == [
        "file:web/a.ts",
        "file:web/api.ts",
        "file:web/b.ts",
        "file:web/components/Button.tsx",
        "file:web/format.ts",
        "folder:(root)",
        "folder:app",
    ]
    file_node = next(n for n in graph.nodes if n.id == "file:web/api.ts")
    assert (file_node.kind, file_node.label, file_node.path, file_node.language) == (
        "file",
        "api.ts",
        "web/api.ts",
        "typescript",
    )
    assert (file_node.files, file_node.loc, file_node.max_ccn) == (1, 18, 1)
    assert edge_set(graph) == {
        ("file:web/a.ts", "file:web/b.ts", 1, True),
        ("file:web/b.ts", "file:web/a.ts", 1, True),
        ("file:web/api.ts", "file:web/format.ts", 1, False),
        ("file:web/components/Button.tsx", "file:web/format.ts", 1, False),
    }
    assert graph.expanded == ["web"]


def test_expanding_the_root_and_unknown_folders() -> None:
    graph = build_graph(FILES, IMPORTS, expand=["(root)", "nope"])
    assert "file:README.md" in {n.id for n in graph.nodes}
    assert graph.expanded == ["(root)", "nope"]
    assert "folder:app" in {n.id for n in graph.nodes}


def test_a_prefix_is_not_a_folder() -> None:
    files = [GraphFile("web/a.ts", None, 1, None), GraphFile("website/b.ts", None, 1, None)]
    graph = build_graph(files, [], expand=["web"])
    assert sorted(n.id for n in graph.nodes) == ["file:web/a.ts", "folder:website"]


def test_expanding_edges_between_a_file_and_a_folder() -> None:
    files = [*FILES, GraphFile("web/index.ts", "typescript", 9, 1)]
    imports = [*IMPORTS, GraphImport("web/index.ts", "app/utils.py", None)]
    graph = build_graph(files, imports, expand=["web"])
    assert ("file:web/index.ts", "folder:app", 1, False) in edge_set(graph)


def test_external_packages() -> None:
    without = build_graph(FILES, IMPORTS)
    assert all(n.kind != "external" for n in without.nodes)
    graph = build_graph(FILES, IMPORTS, include_external=True)
    externals = {n.id: n for n in graph.nodes if n.kind == "external"}
    assert sorted(externals) == ["pkg:axios", "pkg:react", "pkg:requests", "pkg:sys"]
    assert externals["pkg:axios"].path is None and externals["pkg:axios"].files == 0
    assert edge_set(graph) == {
        ("folder:app", "pkg:requests", 1, False),
        ("folder:app", "pkg:sys", 1, False),
        ("folder:web", "pkg:axios", 1, False),
        ("folder:web", "pkg:react", 1, False),
    }


def test_external_packages_are_capped_to_the_most_used() -> None:
    files = [GraphFile("a/x.py", "python", 1, None)]
    imports = [GraphImport("a/x.py", None, f"pkg{i:02d}") for i in range(10)]
    imports += [GraphImport("a/x.py", None, "popular")] * 5
    graph = build_graph(files, imports, include_external=True, max_external=3)
    assert graph.truncated
    assert [n.id for n in graph.nodes if n.kind == "external"] == [
        "pkg:pkg00",
        "pkg:pkg01",
        "pkg:popular",
    ]


def test_nodes_are_capped_to_the_largest() -> None:
    files = [GraphFile(f"d{i:03d}/a.py", None, i + 1, None) for i in range(20)]
    imports = [
        GraphImport("d000/a.py", "d019/a.py", None),
        GraphImport("d018/a.py", "d019/a.py", None),
    ]
    graph = build_graph(files, imports, max_nodes=5)
    assert graph.truncated and len(graph.nodes) == 5
    assert sorted(n.label for n in graph.nodes) == ["d015", "d016", "d017", "d018", "d019"]
    assert edge_set(graph) == {("folder:d018", "folder:d019", 1, False)}  # d000 was dropped


def test_empty_graph_and_determinism() -> None:
    empty = build_graph([], [])
    assert (empty.nodes, empty.edges, empty.truncated) == ([], [], False)
    assert build_graph(FILES, IMPORTS, expand=["web", "app"]) == build_graph(
        list(reversed(FILES)), list(reversed(IMPORTS)), expand=["app", "web"]
    )
