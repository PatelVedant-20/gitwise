import type { GraphEdge, GraphNode } from "@/lib/api/types";

export const NODE_W = 196;
export const NODE_H = 64;
const GAP_X = 132;
const GAP_Y = 36;
const PAD = 24;

export type Edge = {
  source: string;
  target: string;
  weight: number;
  /** Each imports the other, so the edge is drawn once with an arrow at both ends. */
  twoWay: boolean;
};

export type PlacedNode = {
  node: GraphNode;
  x: number;
  y: number;
  layer: number;
};
export type PlacedEdge = Edge & { d: string; labelX: number; labelY: number };
export type Layout = {
  nodes: PlacedNode[];
  edges: PlacedEdge[];
  width: number;
  height: number;
};

/**
 * One edge per pair of nodes. The API may send both directions of a cycle, or one edge with
 * `mutual` set. Edges to unknown nodes and edges from a node to itself are dropped.
 */
export function normalizeEdges(
  edges: readonly GraphEdge[],
  ids: ReadonlySet<string>,
): Edge[] {
  const byPair = new Map<string, Edge>();
  for (const e of edges) {
    if (e.source === e.target || !ids.has(e.source) || !ids.has(e.target))
      continue;
    const key = [e.source, e.target].sort().join("\u0000");
    const seen = byPair.get(key);
    if (!seen) {
      byPair.set(key, {
        source: e.source,
        target: e.target,
        weight: e.weight,
        twoWay: e.mutual,
      });
    } else {
      const opposite = seen.source !== e.source;
      byPair.set(key, {
        ...seen,
        weight: seen.weight + e.weight,
        twoWay: seen.twoWay || e.mutual || opposite,
      });
    }
  }
  return [...byPair.values()];
}

/** Layer numbers: an importer sits left of what it imports. Cycles are broken at a back edge. */
export function assignLayers(
  ids: readonly string[],
  edges: readonly Edge[],
): Map<string, number> {
  const out = new Map<string, string[]>(ids.map((id) => [id, []]));
  for (const e of edges) out.get(e.source)?.push(e.target);

  // Depth-first search, skipping any edge that points back into the path being walked.
  const state = new Map<string, 0 | 1 | 2>();
  const forward = new Map<string, string[]>(ids.map((id) => [id, []]));
  const visit = (id: string) => {
    state.set(id, 1);
    for (const next of out.get(id) ?? []) {
      const s = state.get(next) ?? 0;
      if (s === 1) continue;
      forward.get(id)?.push(next);
      if (s === 0) visit(next);
    }
    state.set(id, 2);
  };
  for (const id of ids) if (!state.get(id)) visit(id);

  // Longest path from the left, in topological order (reverse of finishing order).
  const layer = new Map<string, number>(ids.map((id) => [id, 0]));
  const order: string[] = [];
  const done = new Set<string>();
  const post = (id: string) => {
    done.add(id);
    for (const next of forward.get(id) ?? []) if (!done.has(next)) post(next);
    order.push(id);
  };
  for (const id of ids) if (!done.has(id)) post(id);
  for (const id of order.reverse()) {
    for (const next of forward.get(id) ?? []) {
      layer.set(next, Math.max(layer.get(next) ?? 0, (layer.get(id) ?? 0) + 1));
    }
  }
  return layer;
}

function orderLayers(columns: string[][], edges: readonly Edge[]): string[][] {
  const neighbours = new Map<string, string[]>();
  for (const e of edges) {
    neighbours.set(e.source, [...(neighbours.get(e.source) ?? []), e.target]);
    neighbours.set(e.target, [...(neighbours.get(e.target) ?? []), e.source]);
  }
  const sweep = (from: number, to: number, step: number) => {
    for (let l = from; l !== to; l += step) {
      const reference = new Map(columns[l - step].map((id, i) => [id, i]));
      const current = columns[l];
      const score = (id: string, index: number) => {
        const near = (neighbours.get(id) ?? []).flatMap(
          (n) => reference.get(n) ?? [],
        );
        return near.length
          ? near.reduce((a, b) => a + b, 0) / near.length
          : index;
      };
      columns[l] = current
        .map((id, index) => ({ id, index, s: score(id, index) }))
        .sort((a, b) => a.s - b.s || a.index - b.index)
        .map((x) => x.id);
    }
  };
  for (let round = 0; round < 3; round++) {
    sweep(1, columns.length, 1);
    sweep(columns.length - 2, -1, -1);
  }
  return columns;
}

type Box = { x: number; y: number };

/** A curve from one box to another, with the point to put its label at. */
export function edgeGeometry(
  from: Box,
  to: Box,
): { d: string; labelX: number; labelY: number } {
  const fromMid = from.y + NODE_H / 2;
  const toMid = to.y + NODE_H / 2;
  const sy = fromMid;
  const ey = toMid;
  let sx: number, ex: number, c1x: number, c2x: number;

  if (to.x > from.x) {
    sx = from.x + NODE_W;
    ex = to.x;
    const dx = Math.max(40, (ex - sx) / 2);
    c1x = sx + dx;
    c2x = ex - dx;
  } else if (to.x < from.x) {
    sx = from.x;
    ex = to.x + NODE_W;
    const dx = Math.max(40, (sx - ex) / 2);
    c1x = sx - dx;
    c2x = ex + dx;
  } else {
    // Same column: leave and enter on the right, bowing outward so the line clears the boxes.
    sx = from.x + NODE_W;
    ex = to.x + NODE_W;
    c1x = c2x = sx + 70;
  }
  return {
    d: `M ${sx} ${sy} C ${c1x} ${sy}, ${c2x} ${ey}, ${ex} ${ey}`,
    labelX: (sx + 3 * c1x + 3 * c2x + ex) / 8,
    labelY: (sy + ey) / 2,
  };
}

/** Places the nodes in columns from importer to imported, and draws each edge between them. */
export function layoutGraph(
  nodes: readonly GraphNode[],
  rawEdges: readonly GraphEdge[],
): Layout {
  const ids = nodes.map((n) => n.id);
  const edges = normalizeEdges(rawEdges, new Set(ids));
  const layers = assignLayers(ids, edges);

  const count = Math.max(0, ...layers.values()) + 1;
  const columns: string[][] = Array.from({ length: count }, () => []);
  for (const n of [...nodes].sort((a, b) => a.label.localeCompare(b.label))) {
    columns[layers.get(n.id) ?? 0].push(n.id);
  }
  orderLayers(columns, edges);

  const tallest = Math.max(1, ...columns.map((c) => c.length));
  const columnHeight = (n: number) => n * NODE_H + Math.max(0, n - 1) * GAP_Y;
  const innerHeight = columnHeight(tallest);

  const byId = new Map(nodes.map((n) => [n.id, n]));
  const placed = new Map<string, PlacedNode>();
  columns.forEach((column, layer) => {
    const top = PAD + (innerHeight - columnHeight(column.length)) / 2;
    column.forEach((id, row) => {
      placed.set(id, {
        node: byId.get(id)!,
        layer,
        x: PAD + layer * (NODE_W + GAP_X),
        y: top + row * (NODE_H + GAP_Y),
      });
    });
  });

  return {
    nodes: [...placed.values()],
    edges: edges.map((e) => ({
      ...e,
      ...edgeGeometry(placed.get(e.source)!, placed.get(e.target)!),
    })),
    width: PAD * 2 + count * NODE_W + (count - 1) * GAP_X + 70,
    height: PAD * 2 + innerHeight,
  };
}
