"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { LoadingRegion, Skeleton } from "@/components/ui/skeleton";
import { useRepoContext } from "@/components/repos/repo-context";
import { describeError } from "@/lib/api/error";
import {
  describeNode,
  displayLabel,
  relationsOf,
  relationsText,
} from "@/lib/graph/describe";
import { layoutGraph, normalizeEdges } from "@/lib/graph/layout";
import {
  MAX_DEPTH,
  readSettings,
  settingsQuery,
  toGraphOptions,
  type GraphSettings,
  type GraphView as View,
} from "@/lib/graph/options";
import { useGraph } from "@/lib/graph/queries";
import { filePageHref } from "@/lib/files/hash";
import { cn } from "@/lib/utils";
import { ArchitectureView } from "./architecture-view";
import { DependencyGraph } from "./dependency-graph";
import { DependencyList } from "./dependency-list";

const VIEWS: { id: View; label: string }[] = [
  { id: "architecture", label: "Architecture" },
  { id: "dependencies", label: "Dependencies" },
];

export function GraphView() {
  const { repo } = useRepoContext();
  const router = useRouter();
  const params = useSearchParams();
  const settings = readSettings(new URLSearchParams(params.toString()));
  const base = `/repos/${repo.id}/graph`;

  const change = (next: Partial<GraphSettings>) =>
    router.replace(`${base}${settingsQuery({ ...settings, ...next })}`, {
      scroll: false,
    });

  return (
    <div>
      <nav aria-label="Graph views" className="flex gap-6 border-b border-rule">
        {VIEWS.map(({ id, label }) => (
          <Link
            key={id}
            href={`${base}${settingsQuery({ ...settings, view: id })}`}
            replace
            scroll={false}
            aria-current={settings.view === id ? "page" : undefined}
            className={cn(
              "-mb-px border-b-2 py-3 text-lg",
              settings.view === id
                ? "border-ink font-medium text-ink"
                : "border-transparent text-muted",
            )}
          >
            {label}
          </Link>
        ))}
      </nav>

      <div className="mt-8">
        {settings.view === "architecture" ? (
          <ArchitectureView repoId={repo.id} />
        ) : (
          <Dependencies repoId={repo.id} settings={settings} change={change} />
        )}
      </div>
    </div>
  );
}

type DependenciesProps = {
  repoId: number;
  settings: GraphSettings;
  change: (next: Partial<GraphSettings>) => void;
};

function Dependencies({ repoId, settings, change }: DependenciesProps) {
  const query = useGraph(repoId, toGraphOptions(settings));
  const [selected, setSelected] = useState<string | null>(null);
  const graph = query.data;

  const model = useMemo(() => {
    if (!graph) return null;
    const ids = new Set(graph.nodes.map((n) => n.id));
    return {
      layout: layoutGraph(graph.nodes, graph.edges),
      edges: normalizeEdges(graph.edges, ids),
      byId: new Map(graph.nodes.map((n) => [n.id, n])),
    };
  }, [graph]);

  const controls = (
    <div className="mb-6 flex flex-wrap items-center gap-x-6 gap-y-3">
      <label className="flex items-center gap-2 text-sm">
        Folder depth
        <select
          value={settings.depth}
          onChange={(event) => change({ depth: Number(event.target.value) })}
          className="h-11 rounded-control border border-control bg-paper px-2"
        >
          {Array.from({ length: MAX_DEPTH }, (_, i) => i + 1).map((d) => (
            <option key={d} value={d}>
              {d}
            </option>
          ))}
        </select>
      </label>
      <label className="flex min-h-11 items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={settings.external}
          onChange={(event) => change({ external: event.target.checked })}
          className="size-7"
        />
        Show external packages
      </label>
      {settings.expand.length > 0 ? (
        <ul
          role="list"
          aria-label="Expanded folders"
          className="flex flex-wrap items-center gap-2"
        >
          {settings.expand.map((path) => (
            <li key={path}>
              <Button
                variant="secondary"
                aria-label={`Collapse ${path}`}
                onClick={() =>
                  change({ expand: settings.expand.filter((p) => p !== path) })
                }
              >
                <span className="font-mono text-sm">{path}</span>
                <span aria-hidden="true"> ✕</span>
              </Button>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );

  if (query.isPending) {
    return (
      <div>
        {controls}
        <LoadingRegion label="Loading the dependency graph">
          <Skeleton className="h-72 w-full" />
        </LoadingRegion>
      </div>
    );
  }
  if (query.isError && !graph) {
    return (
      <div>
        {controls}
        <Notice tone="bad" title="Could not load the dependency graph">
          <p>{describeError(query.error)}</p>
          <Button
            variant="secondary"
            className="mt-3"
            pending={query.isFetching}
            pendingLabel="Retrying…"
            onClick={() => void query.refetch()}
          >
            Try again
          </Button>
        </Notice>
      </div>
    );
  }
  if (!graph || !model) return null;

  const node = selected ? (model.byId.get(selected) ?? null) : null;
  const relations = node ? relationsOf(node.id, model.edges, model.byId) : null;
  const describe = (id: string) => {
    const n = model.byId.get(id);
    return n ? relationsText(relationsOf(id, model.edges, model.byId)) : "";
  };

  return (
    <div aria-busy={query.isFetching}>
      {controls}
      {query.isError ? (
        <Notice tone="warn" title="Showing the previous graph" className="mb-4">
          The new view could not be loaded. {describeError(query.error)}
        </Notice>
      ) : null}
      {graph.truncated ? (
        <Notice
          tone="info"
          title="Only part of the graph is shown"
          className="mb-4"
        >
          The graph was cut to its largest parts. Expand a folder, or hide
          external packages, to see more detail.
        </Notice>
      ) : null}

      {graph.nodes.length === 0 ? (
        <p className="text-muted">
          No imports between folders were found. A repository with a single
          folder, or with no source files the parser reads, has nothing to draw.
        </p>
      ) : (
        <>
          <div
            role="region"
            aria-label="Dependency graph"
            tabIndex={0}
            className="relative overflow-auto rounded-control border border-rule bg-paper p-2"
          >
            <DependencyGraph
              layout={model.layout}
              selectedId={node?.id ?? null}
              onSelect={setSelected}
              describe={describe}
            />
          </div>

          <div className="mt-4 flex flex-wrap items-start justify-between gap-x-8 gap-y-3">
            <p role="status" className="max-w-3xl">
              {node && relations ? (
                <>
                  <span className="font-medium">{displayLabel(node)}</span>
                  {describeNode(node, relations).slice(
                    displayLabel(node).length,
                  )}
                </>
              ) : (
                <span className="text-muted">
                  Choose a box to see what it imports and what imports it.
                </span>
              )}
            </p>
            {node?.kind === "folder" &&
            node.path !== null &&
            !settings.expand.includes(node.path) ? (
              <Button
                variant="secondary"
                onClick={() =>
                  change({ expand: [...settings.expand, node.path as string] })
                }
              >
                Expand into files
              </Button>
            ) : null}
            {node?.kind === "file" && node.path !== null ? (
              <Link
                href={filePageHref(repoId, node.path)}
                className="inline-block py-1 underline underline-offset-4"
              >
                Open file
              </Link>
            ) : null}
          </div>

          <dl className="mt-6 max-w-md border-l-2 border-rule pl-4 text-sm text-muted">
            <dt className="font-medium text-ink">Legend</dt>
            <dd>Solid box: folder or file in this repository</dd>
            <dd>Dashed box: external package</dd>
            <dd>
              Arrow: points to what is imported. Arrows at both ends: they
              import each other.
            </dd>
            <dd>A number on an arrow is how many imports it stands for.</dd>
          </dl>

          <h3 className="mb-3 mt-10 text-sm font-medium text-muted">
            The same graph as a table
          </h3>
          <DependencyList nodes={graph.nodes} edges={model.edges} />
        </>
      )}
    </div>
  );
}
