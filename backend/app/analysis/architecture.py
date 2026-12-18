"""Module groups and the connections between them, from the dependency graph.

Pure and deterministic. A group is a folder (the same folders the graph endpoint shows), a
connection is the count of imports from one group's files to another's. A model may later
name and describe the groups (services/architecture.py), but it never decides which groups
exist or how they connect, and its text is checked here before it is accepted.
"""

import json
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from app.analysis.graph_view import ROOT, GraphFile, GraphImport, folder_of
from app.schemas.architecture import (
    Architecture,
    ArchitectureConnection,
    ArchitectureGroup,
)

# Files in these languages describe or configure the project; they are not modules.
NON_CODE_LANGUAGES = frozenset({"markdown", "json", "yaml", "toml", "text", "ini", "xml", "csv"})
MIN_GROUPS = 3
MAX_DEPTH = 3
MAX_GROUPS = 12
MAX_CONNECTIONS = 40
KEY_FILES = 3
MAX_LABEL_CHARS = 40
MAX_DESCRIPTION_CHARS = 300


def choose_depth(paths: Sequence[str]) -> int:
    """The fewest folder levels that give at least MIN_GROUPS groups, else the most groups."""
    best_depth, best_count = 1, 0
    for depth in range(1, MAX_DEPTH + 1):
        count = len({folder_of(path, depth) for path in paths})
        if count >= MIN_GROUPS:
            return depth
        if count > best_count:
            best_depth, best_count = depth, count
    return best_depth


def _plain_label(folder: str) -> str:
    return "Project root" if folder == ROOT else folder


def _plain_description(files: int, loc: int, languages: list[str], key_files: list[str]) -> str:
    noun = "file" if files == 1 else "files"
    text = f"{files} {noun}, {loc} lines"
    if languages:
        text += f", mostly {' and '.join(languages)}"
    text += "."
    if key_files:
        text += f" Most used: {key_files[0]}."
    return text


def build_architecture(files: Iterable[GraphFile], imports: Iterable[GraphImport]) -> Architecture:
    """Groups and connections, with plain labels made from folder names and counts."""
    code = [f for f in files if f.language and f.language not in NON_CODE_LANGUAGES and f.loc > 0]
    if not code:
        return Architecture(
            source="deterministic", depth=1, groups=[], connections=[], truncated=False
        )
    depth = choose_depth([f.path for f in code])
    code_paths = {f.path for f in code}
    folder = {f.path: folder_of(f.path, depth) for f in code}

    loc: Counter[str] = Counter()
    count: Counter[str] = Counter()
    language_loc: dict[str, Counter[str]] = {}
    for file in code:
        group = folder[file.path]
        count[group] += 1
        loc[group] += file.loc
        language_loc.setdefault(group, Counter())[file.language or ""] += file.loc

    imported_by: Counter[str] = Counter()
    pairs: Counter[tuple[str, str]] = Counter()
    for item in imports:
        if item.target is None or item.source == item.target:
            continue
        if item.source not in code_paths or item.target not in code_paths:
            continue
        imported_by[item.target] += 1
        if folder[item.source] != folder[item.target]:
            pairs[(folder[item.source], folder[item.target])] += 1

    ranked = sorted(count, key=lambda g: (-loc[g], g))
    kept = ranked[:MAX_GROUPS]
    truncated = len(ranked) > MAX_GROUPS

    groups: list[ArchitectureGroup] = []
    for name in kept:
        members = [f for f in code if folder[f.path] == name]
        key_files = [
            f.path
            for f in sorted(members, key=lambda f: (-imported_by[f.path], -f.loc, f.path))
            if imported_by[f.path] > 0
        ][:KEY_FILES]
        languages = [
            lang for lang, _ in sorted(language_loc[name].items(), key=lambda kv: (-kv[1], kv[0]))
        ][:2]
        groups.append(
            ArchitectureGroup(
                id=f"folder:{name}",
                path=name,
                label=_plain_label(name),
                description=_plain_description(count[name], loc[name], languages, key_files),
                files=count[name],
                loc=loc[name],
                languages=languages,
                key_files=key_files,
            )
        )

    ids = {name for name in kept}
    edges = [(s, t, w) for (s, t), w in pairs.items() if s in ids and t in ids]
    edges.sort(key=lambda e: (-e[2], e[0], e[1]))
    if len(edges) > MAX_CONNECTIONS:
        truncated = True
        edges = edges[:MAX_CONNECTIONS]
    connections = [
        ArchitectureConnection(
            source=f"folder:{s}",
            target=f"folder:{t}",
            weight=w,
            mutual=(t, s) in pairs,
        )
        for s, t, w in edges
    ]
    return Architecture(
        source="deterministic",
        depth=depth,
        groups=groups,
        connections=connections,
        truncated=truncated,
    )


# ---- the model's labels ---------------------------------------------------------------------


class GroupLabel(BaseModel):
    id: str
    label: str = Field(min_length=1)
    description: str = Field(min_length=1)


class GroupLabels(BaseModel):
    groups: list[GroupLabel]


_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_MARKUP = re.compile(r"[*`#<>]")


def _clean(text: str, limit: int) -> str:
    text = _MARKUP.sub("", _CONTROL.sub(" ", text))
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        cut = text[:limit]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        text = cut[: end + 1] if end > limit // 2 else cut.rstrip() + "…"
    return text


def parse_labels(text: str, expected_ids: Sequence[str]) -> dict[str, tuple[str, str]]:
    """The model's reply as {id: (label, description)}, or ValueError saying what is wrong.

    The reply must name every group exactly once, with the ids it was given and nothing else.
    A reply that does not is rejected whole, not repaired: a half-labelled diagram is worse
    than a plainly labelled one.
    """
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("The reply is not a JSON object.")
    try:
        data: Any = json.loads(text[start : end + 1])
        parsed = GroupLabels.model_validate(data)
    except (ValueError, ValidationError) as exc:
        raise ValueError(f"The reply is not the requested JSON: {type(exc).__name__}.") from None
    found = [g.id for g in parsed.groups]
    if len(found) != len(set(found)):
        raise ValueError("A group id appears twice.")
    unknown = sorted(set(found) - set(expected_ids))
    if unknown:
        raise ValueError(f"Unknown group ids: {', '.join(unknown[:5])}.")
    missing = [i for i in expected_ids if i not in found]
    if missing:
        raise ValueError(f"Missing group ids: {', '.join(missing[:5])}.")
    result: dict[str, tuple[str, str]] = {}
    for group in parsed.groups:
        label = _clean(group.label, MAX_LABEL_CHARS)
        description = _clean(group.description, MAX_DESCRIPTION_CHARS)
        if not label or not description:
            raise ValueError("A label or description is empty.")
        result[group.id] = (label, description)
    return result


def apply_labels(base: Architecture, labels: dict[str, tuple[str, str]]) -> Architecture:
    """The same groups and connections with the model's labels and descriptions."""
    groups = [
        g.model_copy(update={"label": labels[g.id][0], "description": labels[g.id][1]})
        for g in base.groups
    ]
    return base.model_copy(update={"source": "model", "groups": groups})
