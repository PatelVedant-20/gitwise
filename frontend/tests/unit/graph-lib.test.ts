import { describe, expect, it } from "vitest";
import type { GraphEdge, GraphNode } from "@/lib/api/types";
import {
  describeNode,
  joinNames,
  nodeKindText,
  relationsOf,
} from "@/lib/graph/describe";
import {
  NODE_H,
  NODE_W,
  assignLayers,
  layoutGraph,
  normalizeEdges,
} from "@/lib/graph/layout";
import {
  readSettings,
  settingsQuery,
  toGraphOptions,
} from "@/lib/graph/options";

const node = (id: string, over: Partial<GraphNode> = {}): GraphNode => ({
  id,
  kind: "folder",
  label: id.replace(/^\w+:/, ""),
  path: id.replace(/^\w+:/, ""),
  files: 3,
  loc: 100,
  max_ccn: null,
  language: "python",
  internal_edges: 0,
  ...over,
});
const edge = (
  source: string,
  target: string,
  over: Partial<GraphEdge> = {},
): GraphEdge => ({
  source,
  target,
  weight: 1,
  mutual: false,
  ...over,
});

describe("normalizeEdges", () => {
  const ids = new Set(["a", "b", "c"]);
  it("drops self edges and edges to unknown nodes", () => {
    expect(
      normalizeEdges([edge("a", "a"), edge("a", "zzz"), edge("a", "b")], ids),
    ).toHaveLength(1);
  });
  it("merges both directions of a pair into one two-way edge", () => {
    const [only, ...rest] = normalizeEdges(
      [edge("a", "b", { weight: 2 }), edge("b", "a", { weight: 3 })],
      ids,
    );
    expect(rest).toEqual([]);
    expect(only).toMatchObject({
      source: "a",
      target: "b",
      weight: 5,
      twoWay: true,
    });
  });
  it("keeps one direction one-way, and honours the mutual flag", () => {
    expect(normalizeEdges([edge("a", "b")], ids)[0].twoWay).toBe(false);
    expect(
      normalizeEdges([edge("a", "b", { mutual: true })], ids)[0].twoWay,
    ).toBe(true);
  });
});

describe("assignLayers", () => {
  const e = (s: string, t: string) => ({
    source: s,
    target: t,
    weight: 1,
    twoWay: false,
  });
  it("puts importers left of what they import, by longest path", () => {
    const layers = assignLayers(
      ["web", "app", "db", "x"],
      [e("web", "app"), e("app", "db"), e("web", "db")],
    );
    expect([
      layers.get("web"),
      layers.get("app"),
      layers.get("db"),
      layers.get("x"),
    ]).toEqual([0, 1, 2, 0]);
  });
  it("survives a cycle and a longer cycle", () => {
    const layers = assignLayers(
      ["a", "b", "c"],
      [e("a", "b"), e("b", "c"), e("c", "a")],
    );
    expect(new Set(layers.values()).size).toBeGreaterThan(1);
    for (const v of layers.values()) expect(Number.isFinite(v)).toBe(true);
  });
  it("handles no edges and no nodes", () => {
    expect([...assignLayers(["a", "b"], []).values()]).toEqual([0, 0]);
    expect(assignLayers([], []).size).toBe(0);
  });
});

describe("layoutGraph", () => {
  const nodes = [
    node("folder:web"),
    node("folder:app"),
    node("folder:tests"),
    node("external:fastapi", {
      kind: "external",
      path: null,
      label: "fastapi",
    }),
  ];
  const edges = [
    edge("folder:web", "folder:app"),
    edge("folder:tests", "folder:app"),
    edge("folder:app", "external:fastapi"),
  ];

  it("places every node once, in columns from importer to imported", () => {
    const layout = layoutGraph(nodes, edges);
    expect(layout.nodes).toHaveLength(4);
    const x = (id: string) => layout.nodes.find((n) => n.node.id === id)!.x;
    expect(x("folder:web")).toBeLessThan(x("folder:app"));
    expect(x("folder:app")).toBeLessThan(x("external:fastapi"));
    expect(x("folder:web")).toBe(x("folder:tests"));
  });

  it("never overlaps two boxes, and keeps all of them inside the picture", () => {
    const many = Array.from({ length: 30 }, (_, i) => node(`folder:f${i}`));
    const links = many.slice(1).map((n, i) => edge(many[i % 5].id, n.id));
    const layout = layoutGraph(many, links);
    for (const a of layout.nodes) {
      expect(a.x).toBeGreaterThanOrEqual(0);
      expect(a.y).toBeGreaterThanOrEqual(0);
      expect(a.x + NODE_W).toBeLessThanOrEqual(layout.width);
      expect(a.y + NODE_H).toBeLessThanOrEqual(layout.height);
      for (const b of layout.nodes) {
        if (a === b) continue;
        const apart =
          a.x + NODE_W <= b.x ||
          b.x + NODE_W <= a.x ||
          a.y + NODE_H <= b.y ||
          b.y + NODE_H <= a.y;
        expect(apart).toBe(true);
      }
    }
  });

  it("draws each edge from the importer's right side to the imported box's left side", () => {
    const layout = layoutGraph(nodes, edges);
    const web = layout.nodes.find((n) => n.node.id === "folder:web")!;
    const link = layout.edges.find((l) => l.source === "folder:web")!;
    expect(
      link.d.startsWith(`M ${web.x + NODE_W} ${web.y + NODE_H / 2} C`),
    ).toBe(true);
    expect(Number.isFinite(link.labelX) && Number.isFinite(link.labelY)).toBe(
      true,
    );
  });

  it("is the same every time for the same input", () => {
    expect(layoutGraph(nodes, edges)).toEqual(layoutGraph(nodes, edges));
  });

  it("handles one node, no nodes, a cycle and a same-column edge", () => {
    expect(layoutGraph([], []).nodes).toEqual([]);
    expect(layoutGraph([node("folder:a")], []).nodes).toHaveLength(1);
    const cycle = layoutGraph(
      [node("folder:a"), node("folder:b")],
      [
        edge("folder:a", "folder:b", { mutual: true }),
        edge("folder:b", "folder:a", { mutual: true }),
      ],
    );
    expect(cycle.edges).toHaveLength(1);
    expect(cycle.edges[0].twoWay).toBe(true);
    const sameColumn = layoutGraph([node("folder:a"), node("folder:b")], []);
    expect(sameColumn.nodes[0].x).toBe(sameColumn.nodes[1].x);
  });
});

describe("describing nodes", () => {
  const nodes = [
    node("folder:app", { files: 5 }),
    node("folder:web", { language: "typescript", files: 4 }),
    node("folder:tests", { files: 1 }),
    node("external:fastapi", {
      kind: "external",
      path: null,
      label: "fastapi",
      language: null,
    }),
  ];
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const edges = normalizeEdges(
    [
      edge("folder:web", "folder:app"),
      edge("folder:tests", "folder:app"),
      edge("folder:app", "external:fastapi"),
    ],
    new Set(byId.keys()),
  );

  it("builds the sentence from the mockup", () => {
    expect(describeNode(nodes[0], relationsOf("folder:app", edges, byId))).toBe(
      "app/ Python, 5 files, imported by tests/ and web/, uses fastapi",
    );
  });
  it("says so when a node connects to nothing shown", () => {
    expect(describeNode(nodes[1], { imports: [], importedBy: [] })).toMatch(
      /not connected to anything shown/,
    );
  });
  it("counts a two-way edge in both directions", () => {
    const two = normalizeEdges(
      [edge("folder:app", "folder:web", { mutual: true })],
      new Set(byId.keys()),
    );
    expect(
      relationsOf("folder:app", two, byId).imports.map((n) => n.label),
    ).toEqual(["web"]);
    expect(
      relationsOf("folder:app", two, byId).importedBy.map((n) => n.label),
    ).toEqual(["web"]);
  });
  it("words kinds and lists", () => {
    expect(nodeKindText(nodes[3])).toBe("external package");
    expect(nodeKindText(node("file:a.py", { kind: "file", loc: 1 }))).toBe(
      "Python, 1 line",
    );
    expect(joinNames(["a"])).toBe("a");
    expect(joinNames(["a", "b", "c"])).toBe("a, b and c");
    expect(joinNames(["a", "b", "c", "d"], 2)).toBe("a, b and 2 more");
  });
});

describe("graph settings in the address", () => {
  it("reads defaults and ignores bad values", () => {
    expect(readSettings(new URLSearchParams(""))).toEqual({
      view: "dependencies",
      depth: 1,
      external: false,
      expand: [],
    });
    expect(
      readSettings(new URLSearchParams("depth=9&view=x&external=yes")).depth,
    ).toBe(1);
    expect(
      readSettings(
        new URLSearchParams(
          "depth=2&view=architecture&external=1&expand=app&expand=app&expand=web",
        ),
      ),
    ).toEqual({
      view: "architecture",
      depth: 2,
      external: true,
      expand: ["app", "web"],
    });
  });
  it("leaves defaults out of the address, and round-trips the rest", () => {
    const base = {
      view: "dependencies" as const,
      depth: 1,
      external: false,
      expand: [],
    };
    expect(settingsQuery(base)).toBe("");
    const full = {
      view: "architecture" as const,
      depth: 3,
      external: true,
      expand: ["a b", "(root)"],
    };
    expect(
      readSettings(new URLSearchParams(settingsQuery(full).slice(1))),
    ).toEqual(full);
    expect(toGraphOptions(full)).toEqual({
      depth: 3,
      expand: ["a b", "(root)"],
      external: true,
    });
  });
});
