import { Table, Td, Th } from "@/components/ui/table";
import type { GraphNode } from "@/lib/api/types";
import {
  displayLabel,
  joinNames,
  nodeKindText,
  relationsOf,
} from "@/lib/graph/describe";
import type { Edge } from "@/lib/graph/layout";

/** The graph as a table, for people who cannot use the picture and for copying from. */
export function DependencyList({
  nodes,
  edges,
}: {
  nodes: readonly GraphNode[];
  edges: readonly Edge[];
}) {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const rows = [...nodes].sort((a, b) => a.label.localeCompare(b.label));
  return (
    <Table caption="Dependencies as a table" className="text-sm">
      <thead>
        <tr>
          <Th>Name</Th>
          <Th>What it is</Th>
          <Th>Imports</Th>
          <Th>Imported by</Th>
        </tr>
      </thead>
      <tbody>
        {rows.map((node) => {
          const rel = relationsOf(node.id, edges, byId);
          return (
            <tr key={node.id}>
              <Th
                scope="row"
                className="border-b border-rule font-mono font-normal text-ink"
              >
                {displayLabel(node)}
              </Th>
              <Td>{nodeKindText(node)}</Td>
              <Td>
                {rel.imports.length
                  ? joinNames(rel.imports.map(displayLabel), 8)
                  : "Nothing shown"}
              </Td>
              <Td>
                {rel.importedBy.length
                  ? joinNames(rel.importedBy.map(displayLabel), 8)
                  : "Nothing shown"}
              </Td>
            </tr>
          );
        })}
      </tbody>
    </Table>
  );
}
