"use client";

import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { Table, Td, Th } from "@/components/ui/table";
import { LoadingRegion, Skeleton } from "@/components/ui/skeleton";
import { describeError } from "@/lib/api/error";
import { formatCount } from "@/lib/format";
import { joinNames } from "@/lib/graph/describe";
import { useArchitecture } from "@/lib/repos/overview-queries";
import { languageName } from "@/lib/repos/status";

/** The module groups from the architecture endpoint, with how they depend on each other. */
export function ArchitectureView({ repoId }: { repoId: number }) {
  const query = useArchitecture(repoId, true);

  if (query.isPending) {
    return (
      <LoadingRegion label="Loading architecture">
        <Skeleton className="h-6 w-full" />
        <Skeleton className="mt-3 h-6 w-5/6" />
        <Skeleton className="mt-3 h-6 w-2/3" />
      </LoadingRegion>
    );
  }
  if (query.isError) {
    return (
      <Notice tone="bad" title="Could not load the architecture">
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
    );
  }
  const { groups, connections, source, truncated } = query.data;
  if (groups.length === 0) {
    return (
      <p className="text-muted">
        No module groups were found in this repository.
      </p>
    );
  }
  const label = (id: string) => groups.find((g) => g.id === id)?.label ?? id;
  const sentences = connections.map((c) =>
    c.mutual
      ? `${label(c.source)} and ${label(c.target)} import each other`
      : `${label(c.source)} imports ${label(c.target)}`,
  );

  return (
    <div>
      <Table caption="Module groups" className="text-sm">
        <thead>
          <tr>
            <Th>Group</Th>
            <Th>What it is for</Th>
            <Th numeric>Files</Th>
            <Th numeric>Lines</Th>
            <Th>Languages</Th>
          </tr>
        </thead>
        <tbody>
          {groups.map((group) => (
            <tr key={group.id}>
              <Th
                scope="row"
                className="border-b border-rule align-top font-normal text-ink"
              >
                <span className="font-medium">{group.label}</span>
                <span className="block font-mono text-xs text-muted">
                  {group.path}
                </span>
              </Th>
              <Td className="align-top">{group.description}</Td>
              <Td numeric className="align-top">
                {formatCount(group.files)}
              </Td>
              <Td numeric className="align-top">
                {formatCount(group.loc)}
              </Td>
              <Td className="align-top">
                {joinNames(group.languages.map(languageName))}
              </Td>
            </tr>
          ))}
        </tbody>
      </Table>
      <h3 className="mt-8 text-sm font-medium text-muted">
        How they depend on each other
      </h3>
      {sentences.length === 0 ? (
        <p className="mt-2 text-muted">
          These groups do not import each other.
        </p>
      ) : (
        <ul role="list" className="mt-2 space-y-1">
          {sentences.map((s) => (
            <li key={s}>{s}</li>
          ))}
        </ul>
      )}
      <p className="mt-6 text-sm text-muted">
        {source === "model"
          ? "Names and descriptions were written by a model from the folder structure."
          : "Names and descriptions come from folder names and counts."}
        {truncated ? " Only the largest groups are shown." : ""}
      </p>
    </div>
  );
}
