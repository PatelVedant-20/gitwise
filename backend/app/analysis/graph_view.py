"""A readable dependency graph: folders by default, files where the caller asks for them.

Every file-level import is counted into the node its two ends belong to, so a 5,000 file
repo can be shown as a dozen folders and expanded one folder at a time.
"""

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from app.schemas.views import GraphEdge, GraphNode, GraphOut

ROOT = "(root)"
MAX_NODES = 500
MAX_EXTERNAL = 30


@dataclass(frozen=True)
class GraphFile:
    path: str
    language: str | None
    loc: int
    complexity: int | None


@dataclass(frozen=True)
class GraphImport:
    source: str  # file path
    target: str | None  # file path in the repository, or None for an external package
    external_pkg: str | None


def folder_of(path: str, depth: int) -> str:
    """The first `depth` folders of a file's directory, or "(root)" for a top-level file."""
    folders = path.split("/")[:-1]
    return "/".join(folders[:depth]) if folders else ROOT


def _inside(path: str, folder: str) -> bool:
    if folder == ROOT:
        return "/" not in path
    return path.startswith(folder + "/")


def build_graph(
    files: Iterable[GraphFile],
    imports: Iterable[GraphImport],
    *,
    depth: int = 1,
    expand: Sequence[str] = (),
    include_external: bool = False,
    max_nodes: int = MAX_NODES,
    max_external: int = MAX_EXTERNAL,
) -> GraphOut:
    expanded = sorted(set(expand))

    def node_id(path: str) -> str:
        if any(_inside(path, folder) for folder in expanded):
            return f"file:{path}"
        return f"folder:{folder_of(path, depth)}"

    nodes: dict[str, GraphNode] = {}
    for file in files:
        key = node_id(file.path)
        node = nodes.get(key)
        if node is None:
            is_file = key.startswith("file:")
            label = file.path.rsplit("/", 1)[-1] if is_file else key.removeprefix("folder:")
            node = GraphNode(
                id=key,
                kind="file" if is_file else "folder",
                label=label,
                path=file.path if is_file else key.removeprefix("folder:"),
                files=0,
                loc=0,
                max_ccn=None,
                language=file.language if is_file else None,
                internal_edges=0,
            )
            nodes[key] = node
        node.files += 1
        node.loc += file.loc
        if file.complexity is not None:
            node.max_ccn = max(node.max_ccn or 0, file.complexity)

    weights: Counter[tuple[str, str]] = Counter()
    package_uses: Counter[str] = Counter()
    package_edges: Counter[tuple[str, str]] = Counter()
    for item in imports:
        source = node_id(item.source)
        if source not in nodes:
            continue
        if item.target is not None:
            target = node_id(item.target)
            if target not in nodes:
                continue
            if source == target:
                nodes[source].internal_edges += 1
            else:
                weights[(source, target)] += 1
        elif include_external and item.external_pkg:
            package_uses[item.external_pkg] += 1
            package_edges[(source, f"pkg:{item.external_pkg}")] += 1

    truncated = False
    if len(nodes) > max_nodes:
        truncated = True
        keep = sorted(nodes.values(), key=lambda n: (-n.loc, n.id))[:max_nodes]
        nodes = {n.id: n for n in keep}
        weights = Counter({k: v for k, v in weights.items() if k[0] in nodes and k[1] in nodes})

    if include_external:
        top = [name for name, _ in sorted(package_uses.items(), key=lambda kv: (-kv[1], kv[0]))]
        if len(top) > max_external:
            truncated = True
        for name in top[:max_external]:
            key = f"pkg:{name}"
            nodes[key] = GraphNode(
                id=key,
                kind="external",
                label=name,
                path=None,
                files=0,
                loc=0,
                max_ccn=None,
                language=None,
                internal_edges=0,
            )
        for (source, target), weight in package_edges.items():
            if source in nodes and target in nodes:
                weights[(source, target)] += weight

    edges = [
        GraphEdge(
            source=source,
            target=target,
            weight=weight,
            mutual=(target, source) in weights,
        )
        for (source, target), weight in sorted(weights.items())
    ]
    return GraphOut(
        depth=depth,
        expanded=expanded,
        nodes=sorted(nodes.values(), key=lambda n: n.id),
        edges=edges,
        truncated=truncated,
    )
