"use client";

import { useId, useMemo, type KeyboardEvent } from "react";
import { displayLabel, nodeKindText } from "@/lib/graph/describe";
import { NODE_H, NODE_W, type Layout } from "@/lib/graph/layout";

type Props = {
  layout: Layout;
  selectedId: string | null;
  onSelect: (id: string) => void;
  /** What a screen reader hears after a node's name: what it imports and what imports it. */
  describe: (id: string) => string;
};

const clip = (text: string, max: number) =>
  text.length > max ? `${text.slice(0, max - 1)}…` : text;

/**
 * The graph as plain SVG: boxes for folders, files and packages, arrows from importer to
 * imported. Boxes are buttons in the tab order. Nothing here moves, so there is no motion to
 * switch off. A table with the same facts follows the graph on the page.
 */
export function DependencyGraph({
  layout,
  selectedId,
  onSelect,
  describe,
}: Props) {
  const marker = useId().replace(/:/g, "");
  const related = useMemo(() => {
    const ids = new Set<string>();
    if (selectedId) {
      for (const e of layout.edges) {
        if (e.source === selectedId || e.target === selectedId) {
          ids.add(e.source);
          ids.add(e.target);
        }
      }
    }
    return ids;
  }, [layout.edges, selectedId]);

  function onKeyDown(event: KeyboardEvent<SVGGElement>, id: string) {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      onSelect(id);
    }
  }

  return (
    <>
      <svg
        role="group"
        aria-label="Dependency graph. Each box is a button. Arrows point from the code that imports to the code it imports."
        width={layout.width}
        height={layout.height}
        viewBox={`0 0 ${layout.width} ${layout.height}`}
        className="block max-w-none"
      >
        <defs>
          <marker
            id={`${marker}-end`}
            viewBox="0 0 10 10"
            refX="9"
            refY="5"
            markerWidth="8"
            markerHeight="8"
            orient="auto"
          >
            <path d="M 0 0 L 10 5 L 0 10 z" fill="currentColor" />
          </marker>
          <marker
            id={`${marker}-start`}
            viewBox="0 0 10 10"
            refX="1"
            refY="5"
            markerWidth="8"
            markerHeight="8"
            orient="auto"
          >
            <path d="M 10 0 L 0 5 L 10 10 z" fill="currentColor" />
          </marker>
        </defs>

        <g fill="none" aria-hidden="true">
          {layout.edges.map((edge) => {
            const active =
              selectedId !== null &&
              (edge.source === selectedId || edge.target === selectedId);
            return (
              <g
                key={`${edge.source}>${edge.target}`}
                className={active ? "text-ink" : "text-control"}
              >
                <path
                  d={edge.d}
                  stroke="currentColor"
                  strokeWidth={
                    active ? 2.5 : Math.min(1.5 + Math.log2(edge.weight), 3.5)
                  }
                  markerEnd={`url(#${marker}-end)`}
                  markerStart={
                    edge.twoWay ? `url(#${marker}-start)` : undefined
                  }
                />
                {edge.weight > 1 ? (
                  <text
                    x={edge.labelX}
                    y={edge.labelY - 6}
                    textAnchor="middle"
                    className="fill-muted text-[11px]"
                    stroke="var(--color-paper)"
                    strokeWidth={4}
                    paintOrder="stroke"
                  >
                    {edge.weight}
                  </text>
                ) : null}
              </g>
            );
          })}
        </g>

        {layout.nodes.map(({ node, x, y }, index) => {
          const selected = node.id === selectedId;
          const external = node.kind === "external";
          const label = displayLabel(node);
          return (
            <g
              key={node.id}
              role="button"
              tabIndex={0}
              aria-pressed={selected}
              aria-label={`${clip(label, 24)} ${clip(nodeKindText(node), 28)}`}
              aria-describedby={`${marker}-${index}`}
              onClick={() => onSelect(node.id)}
              onKeyDown={(event) => onKeyDown(event, node.id)}
              className="cursor-pointer outline-offset-2"
              transform={`translate(${x} ${y})`}
            >
              {label.length > 24 ? <title>{label}</title> : null}
              <rect
                width={NODE_W}
                height={NODE_H}
                rx={4}
                className={
                  selected || related.has(node.id)
                    ? "fill-marker"
                    : "fill-paper"
                }
                stroke="var(--color-ink)"
                strokeWidth={selected ? 3 : 1.25}
                strokeDasharray={external ? "5 4" : undefined}
              />
              {/* One text element, so its words read as one line: "app/ Python, 5 files". */}
              <text
                x={NODE_W / 2}
                textAnchor="middle"
                className="fill-ink text-[14px] font-semibold"
              >
                <tspan x={NODE_W / 2} y={26}>
                  {clip(label, 24)}
                </tspan>{" "}
                <tspan
                  x={NODE_W / 2}
                  y={46}
                  className="fill-muted text-[12px] font-normal"
                >
                  {clip(nodeKindText(node), 28)}
                </tspan>
              </text>
            </g>
          );
        })}
      </svg>
      {/* Hidden, not part of the picture: read after a box's name, so the name stays its visible text. */}
      {layout.nodes.map(({ node }, index) => (
        <span key={node.id} id={`${marker}-${index}`} hidden>
          {describe(node.id)}
        </span>
      ))}
    </>
  );
}
