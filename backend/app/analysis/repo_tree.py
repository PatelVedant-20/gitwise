"""The folder tree of an indexed repository, built from the flat file list."""

from collections.abc import Iterable
from dataclasses import dataclass

from app.schemas.views import TreeNode

# Deeper folders are folded into this level, so the nested response (and the recursive
# serialisation of it) stays bounded whatever a repository does.
MAX_DEPTH = 32


@dataclass(frozen=True)
class TreeFile:
    path: str
    language: str | None
    loc: int
    complexity: int | None
    churn: int | None


def build_tree(files: Iterable[TreeFile]) -> TreeNode:
    root = TreeNode(name="", path="", kind="dir", loc=0)
    folders: dict[str, TreeNode] = {"": root}
    for file in sorted(files, key=lambda f: f.path):
        parts = file.path.split("/")
        folder_parts = parts[:-1][:MAX_DEPTH]
        parent = root
        for index in range(len(folder_parts)):
            folder_path = "/".join(folder_parts[: index + 1])
            folder = folders.get(folder_path)
            if folder is None:
                folder = TreeNode(name=folder_parts[index], path=folder_path, kind="dir", loc=0)
                folders[folder_path] = folder
                parent.children.append(folder)
            parent = folder
        # Past MAX_DEPTH the rest of the path becomes the file's name.
        name = "/".join(parts[len(folder_parts) :])
        parent.children.append(
            TreeNode(
                name=name,
                path=file.path,
                kind="file",
                language=file.language,
                loc=file.loc,
                complexity=file.complexity,
                churn=file.churn,
            )
        )

    def level(folder: TreeNode) -> int:
        return folder.path.count("/") + 1 if folder.path else 0  # The root is level 0

    # Deepest first, so a folder's totals are complete before its parent adds them up.
    for folder in sorted(folders.values(), key=lambda f: -level(f)):
        folder.children.sort(key=lambda n: (n.kind == "file", n.name.lower(), n.name))
        folder.loc = sum(child.loc for child in folder.children)
        measured = [c.complexity for c in folder.children if c.complexity is not None]
        folder.complexity = max(measured) if measured else None
    return root
