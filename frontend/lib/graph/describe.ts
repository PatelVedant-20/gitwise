import type { GraphNode } from "@/lib/api/types";
import { languageName } from "@/lib/repos/status";
import type { Edge } from "./layout";

/** "a", "a and b", "a, b and c", and "a, b, c and 2 more" past `limit`. */
export function joinNames(names: readonly string[], limit = 5): string {
  const shown = names.slice(0, limit);
  const rest = names.length - shown.length;
  if (rest > 0) return `${shown.join(", ")} and ${rest} more`;
  if (shown.length <= 1) return shown.join("");
  return `${shown.slice(0, -1).join(", ")} and ${shown[shown.length - 1]}`;
}

/** What a node is: "Python, 5 files", "Python, 120 lines", "external package". */
export function nodeKindText(node: GraphNode): string {
  if (node.kind === "external") return "external package";
  const language = node.language ? languageName(node.language) : null;
  const size =
    node.kind === "folder"
      ? `${node.files} ${node.files === 1 ? "file" : "files"}`
      : `${node.loc} ${node.loc === 1 ? "line" : "lines"}`;
  return language ? `${language}, ${size}` : size;
}

export const displayLabel = (node: GraphNode): string =>
  node.kind === "folder" ? `${node.label.replace(/\/$/, "")}/` : node.label;

export type Relations = { imports: GraphNode[]; importedBy: GraphNode[] };

/** Who a node imports and who imports it. A two-way edge counts in both directions. */
export function relationsOf(
  id: string,
  edges: readonly Edge[],
  byId: ReadonlyMap<string, GraphNode>,
): Relations {
  const imports: GraphNode[] = [];
  const importedBy: GraphNode[] = [];
  const add = (list: GraphNode[], other: string) => {
    const node = byId.get(other);
    if (node && !list.includes(node)) list.push(node);
  };
  for (const e of edges) {
    if (e.source === id) add(imports, e.target);
    if (e.target === id) add(importedBy, e.source);
    if (e.twoWay && e.source === id) add(importedBy, e.target);
    if (e.twoWay && e.target === id) add(imports, e.source);
  }
  const byLabel = (a: GraphNode, b: GraphNode) =>
    a.label.localeCompare(b.label);
  return {
    imports: imports.sort(byLabel),
    importedBy: importedBy.sort(byLabel),
  };
}

/** "imported by web/ and tests/, uses fastapi", or "not connected to anything shown". */
export function relationsText(relations: Relations): string {
  const parts: string[] = [];
  if (relations.importedBy.length)
    parts.push(
      `imported by ${joinNames(relations.importedBy.map(displayLabel))}`,
    );
  if (relations.imports.length)
    parts.push(`uses ${joinNames(relations.imports.map(displayLabel))}`);
  return parts.join(", ") || "not connected to anything shown";
}

/** "app/ Python, 5 files, imported by web/ and tests/, uses fastapi" */
export function describeNode(node: GraphNode, relations: Relations): string {
  const connected = relations.importedBy.length + relations.imports.length > 0;
  const text =
    connected || node.kind !== "external" ? relationsText(relations) : "";
  return [`${displayLabel(node)} ${nodeKindText(node)}`, text]
    .filter(Boolean)
    .join(", ");
}
