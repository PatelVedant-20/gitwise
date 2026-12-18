"""analysis/architecture.py: groups and connections from the graph, and the model's labels."""

import json

import pytest

from app.analysis.architecture import (
    MAX_CONNECTIONS,
    MAX_GROUPS,
    apply_labels,
    build_architecture,
    choose_depth,
    parse_labels,
)
from app.analysis.graph_view import GraphFile, GraphImport


def file(path: str, loc: int = 10, language: str | None = "python") -> GraphFile:
    return GraphFile(path, language, loc, None)


def imp(source: str, target: str | None, pkg: str | None = None) -> GraphImport:
    return GraphImport(source, target, pkg)


APP = [
    file("app/service.py", 60),
    file("app/models.py", 20),
    file("app/utils.py", 20),
    file("web/api.ts", 18, "typescript"),
    file("web/format.ts", 5, "typescript"),
    file("tests/test_service.py", 5),
    file("README.md", 5, "markdown"),
    file("package.json", 15, "json"),
    file("main.py", 8),
]
EDGES = [
    imp("app/service.py", "app/models.py"),
    imp("app/models.py", "app/service.py"),
    imp("app/service.py", "app/utils.py"),
    imp("main.py", "app/service.py"),
    imp("tests/test_service.py", "app/service.py"),
    imp("web/api.ts", "web/format.ts"),
    imp("app/utils.py", None, "requests"),
]


# ---- groups ----------------------------------------------------------------------------------


def test_groups_are_folders_with_their_size_languages_and_key_files() -> None:
    result = build_architecture(APP, EDGES)
    by_id = {g.id: g for g in result.groups}
    assert result.source == "deterministic" and result.depth == 1 and not result.truncated
    assert set(by_id) == {
        "folder:app",
        "folder:web",
        "folder:tests",
        "folder:(root)",
    }  # README and package.json are not modules
    app = by_id["folder:app"]
    assert (app.path, app.files, app.loc, app.languages) == ("app", 3, 100, ["python"])
    assert app.key_files == ["app/service.py", "app/models.py", "app/utils.py"]
    web = by_id["folder:web"]
    assert web.languages == ["typescript"] and web.key_files == ["web/format.ts"]
    assert by_id["folder:(root)"].files == 1  # Only main.py; the manifests are left out


def test_groups_are_ordered_largest_first_and_ids_match_the_graph_endpoint() -> None:
    result = build_architecture(APP, EDGES)
    assert [g.id for g in result.groups] == [
        "folder:app",
        "folder:web",
        "folder:(root)",
        "folder:tests",
    ]
    assert all(g.id == f"folder:{g.path}" for g in result.groups)


def test_plain_labels_come_from_folder_names_and_counts() -> None:
    by_id = {g.id: g for g in build_architecture(APP, EDGES).groups}
    assert by_id["folder:app"].label == "app"
    assert by_id["folder:(root)"].label == "Project root"
    assert by_id["folder:app"].description == (
        "3 files, 100 lines, mostly python. Most used: app/service.py."
    )
    assert by_id["folder:tests"].description == "1 file, 5 lines, mostly python."


def test_the_two_biggest_languages_are_listed() -> None:
    files = [
        file("a/x.py", 50),
        file("a/y.ts", 30, "typescript"),
        file("a/z.go", 10, "go"),
        file("b/q.py", 5),
        file("c/q.py", 5),
    ]
    assert build_architecture(files, []).groups[0].languages == ["python", "typescript"]


# ---- connections -----------------------------------------------------------------------------


def test_connections_count_imports_between_groups_and_flag_cycles() -> None:
    result = build_architecture(APP, EDGES)
    triples = {(c.source, c.target): (c.weight, c.mutual) for c in result.connections}
    assert triples == {
        ("folder:(root)", "folder:app"): (1, False),
        ("folder:tests", "folder:app"): (1, False),
    }  # Imports inside a folder, to externals and to non-code files are not connections


def test_a_cycle_between_two_folders_is_mutual() -> None:
    files = [file("a/x.py"), file("b/y.py"), file("c/z.py")]
    edges = [imp("a/x.py", "b/y.py"), imp("b/y.py", "a/x.py"), imp("a/x.py", "b/y.py")]
    result = build_architecture(files, edges)
    assert {(c.source, c.target, c.weight, c.mutual) for c in result.connections} == {
        ("folder:a", "folder:b", 2, True),
        ("folder:b", "folder:a", 1, True),
    }


def test_imports_of_unknown_files_are_ignored() -> None:
    files = [file("a/x.py"), file("b/y.py"), file("c/z.py")]
    edges = [imp("a/x.py", "gone.py"), imp("gone.py", "a/x.py"), imp("a/x.py", "a/x.py")]
    assert build_architecture(files, edges).connections == []


# ---- depth -----------------------------------------------------------------------------------


def test_a_single_top_folder_is_opened_up_one_level() -> None:
    files = [file("src/api/a.py"), file("src/db/b.py"), file("src/web/c.py"), file("src/main.py")]
    result = build_architecture(files, [])
    assert result.depth == 2
    assert {g.path for g in result.groups} == {"src/api", "src/db", "src/web", "src"}


def test_choose_depth_prefers_the_fewest_levels_with_three_groups() -> None:
    assert choose_depth(["a/x", "b/y", "c/z"]) == 1
    assert choose_depth(["src/a/x", "src/b/y", "src/c/z"]) == 2
    # Never fewer than three groups available: the depth with the most groups wins.
    assert choose_depth(["a/x/1", "a/y/2"]) == 2
    assert choose_depth(["a/b/c/d/x", "a/b/c/e/y", "a/b/c/f/z"]) == 1  # Levels are capped at 3
    assert choose_depth(["x.py"]) == 1


def test_a_repo_with_two_groups_still_has_two_groups() -> None:
    result = build_architecture([file("a/x.py"), file("b/y.py")], [])
    assert result.depth == 1 and len(result.groups) == 2


# ---- limits and empties -------------------------------------------------------------------


def test_no_code_means_no_groups() -> None:
    docs = [file("README.md", 5, "markdown"), file("a.json", 2, "json"), file("empty.py", 0)]
    result = build_architecture(docs, [])
    assert (result.groups, result.connections, result.truncated) == ([], [], False)
    assert build_architecture([], []).groups == []


def test_the_smallest_groups_are_dropped_beyond_the_cap() -> None:
    files = [file(f"g{i:02d}/x.py", 100 - i) for i in range(MAX_GROUPS + 5)]
    edges = [imp("g00/x.py", f"g{i:02d}/x.py") for i in range(1, MAX_GROUPS + 5)]
    result = build_architecture(files, edges)
    assert len(result.groups) == MAX_GROUPS and result.truncated
    kept = {g.id for g in result.groups}
    assert "folder:g00" in kept and f"folder:g{MAX_GROUPS + 4:02d}" not in kept
    assert all(c.source in kept and c.target in kept for c in result.connections)


def test_connections_are_capped_strongest_first() -> None:
    names = [f"g{i:02d}" for i in range(MAX_GROUPS)]
    files = [file(f"{n}/x.py", 50) for n in names]
    edges = [imp(f"{a}/x.py", f"{b}/x.py") for a in names for b in names if a != b] + [
        imp("g00/x.py", "g01/x.py")
    ] * 5
    result = build_architecture(files, edges)
    assert len(result.connections) == MAX_CONNECTIONS and result.truncated
    assert result.connections[0].weight == 6  # g00 -> g01 is the heaviest


def test_the_result_is_the_same_whatever_order_the_input_comes_in() -> None:
    forward = build_architecture(APP, EDGES)
    backward = build_architecture(list(reversed(APP)), list(reversed(EDGES)))
    assert forward == backward


# ---- the model's labels ----------------------------------------------------------------------

IDS = ["folder:app", "folder:web"]


def reply(*groups: dict[str, str]) -> str:
    return json.dumps({"groups": list(groups)})


def group(id_: str, label: str = "Label", description: str = "Does things.") -> dict[str, str]:
    return {"id": id_, "label": label, "description": description}


def test_a_valid_reply_is_parsed() -> None:
    text = reply(group("folder:app", "Core", "Order logic."), group("folder:web", "Client", "UI."))
    assert parse_labels(text, IDS) == {
        "folder:app": ("Core", "Order logic."),
        "folder:web": ("Client", "UI."),
    }


def test_a_reply_wrapped_in_a_code_fence_or_prose_is_still_read() -> None:
    body = reply(group("folder:app"), group("folder:web"))
    assert set(parse_labels(f"```json\n{body}\n```", IDS)) == set(IDS)
    assert set(parse_labels(f"Here you go: {body} Hope it helps!", IDS)) == set(IDS)


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("", "not a JSON object"),
        ("no json here", "not a JSON object"),
        ("{not json}", "not the requested JSON"),
        ("[1, 2]", "not a JSON object"),
        ('{"groups": "x"}', "not the requested JSON"),
        ('{"other": []}', "not the requested JSON"),
        (reply({"id": "folder:app", "label": "A"}), "not the requested JSON"),
        (reply(group("folder:app", "")), "not the requested JSON"),
        (reply(group("folder:app"), group("folder:app"), group("folder:web")), "twice"),
        (reply(group("folder:app")), "Missing group ids: folder:web"),
        (reply(group("folder:app"), group("folder:web"), group("folder:evil")), "Unknown"),
        (reply(group("folder:app"), group("folder:other")), "Unknown group ids: folder:other"),
        (reply(group("folder:app", "   "), group("folder:web")), "empty"),
        (reply(group("folder:app", "<>"), group("folder:web")), "empty"),
    ],
)
def test_a_bad_reply_is_rejected_whole(text: str, problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        parse_labels(text, IDS)


def test_text_is_cleaned_and_bounded() -> None:
    text = reply(
        group("folder:app", "**Core**\n`logic`", "Does <script>alert(1)</script> things.\n\nOk."),
        group("folder:web", "L" * 100, "Sentence one. " * 100),
    )
    labels = parse_labels(text, IDS)
    assert labels["folder:app"] == ("Core logic", "Does scriptalert(1)/script things. Ok.")
    label, description = labels["folder:web"]
    assert len(label) <= 41 and len(description) <= 300 and description.endswith(".")


def test_labels_are_applied_without_touching_the_structure() -> None:
    base = build_architecture(APP, EDGES)
    labels = {g.id: (f"L-{g.path}", f"D-{g.path}") for g in base.groups}
    labelled = apply_labels(base, labels)
    assert labelled.source == "model" and base.source == "deterministic"
    assert labelled.connections == base.connections and labelled.depth == base.depth
    assert [(g.id, g.files, g.loc, g.key_files) for g in labelled.groups] == [
        (g.id, g.files, g.loc, g.key_files) for g in base.groups
    ]
    assert labelled.groups[0].label == "L-app" and labelled.groups[0].description == "D-app"
