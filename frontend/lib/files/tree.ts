import type { TreeNode } from "@/lib/api/types";

export type Row = {
  node: TreeNode;
  depth: number;
  /** Position among siblings, counted from 1, for assistive technology. */
  posInSet: number;
  setSize: number;
  parent: string | null;
};

/** The folder and files that match a search, keeping the folders that lead to them. */
export function filterTree(node: TreeNode, query: string): TreeNode | null {
  const q = query.trim().toLowerCase();
  if (q === "") return node;
  const keep = (n: TreeNode): TreeNode | null => {
    if (n.kind === "file") return n.path.toLowerCase().includes(q) ? n : null;
    const children = (n.children ?? []).flatMap((c) => keep(c) ?? []);
    return children.length > 0 ? { ...n, children } : null;
  };
  // The root itself is always kept, so an empty result still has a root.
  return {
    ...node,
    children: (node.children ?? []).flatMap((c) => keep(c) ?? []),
  };
}

export function countFiles(node: TreeNode): number {
  if (node.kind === "file") return 1;
  return (node.children ?? []).reduce((sum, c) => sum + countFiles(c), 0);
}

/** The rows that are on screen: a folder's children appear only while it is open. */
export function visibleRows(
  root: TreeNode,
  open: ReadonlySet<string>,
  openAll: boolean,
): Row[] {
  const rows: Row[] = [];
  const walk = (children: TreeNode[], depth: number, parent: string | null) => {
    children.forEach((node, index) => {
      rows.push({
        node,
        depth,
        posInSet: index + 1,
        setSize: children.length,
        parent,
      });
      if (node.kind === "dir" && (openAll || open.has(node.path))) {
        walk(node.children ?? [], depth + 1, node.path);
      }
    });
  };
  walk(root.children ?? [], 1, null);
  return rows;
}

/** Every folder above a file, so the file can be shown. */
export function ancestorsOf(path: string): string[] {
  const parts = path.split("/").slice(0, -1);
  return parts.map((_, i) => parts.slice(0, i + 1).join("/"));
}

export function findNode(root: TreeNode, path: string): TreeNode | null {
  if (root.path === path) return root;
  for (const child of root.children ?? []) {
    if (path === child.path || path.startsWith(`${child.path}/`)) {
      const found = findNode(child, path);
      if (found) return found;
    }
  }
  return null;
}
