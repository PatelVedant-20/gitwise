"use client";

import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { LoadingRegion, Skeleton } from "@/components/ui/skeleton";
import { describeError } from "@/lib/api/error";
import type { RepoListItem } from "@/lib/api/types";
import { useRemoveRepo, useRepos } from "@/lib/repos/queries";
import { repoState } from "@/lib/repos/status";
import { AddRepoForm } from "./add-repo-form";
import { EmptyState } from "./empty-state";
import { RepoTable } from "./repo-table";

function ListSkeleton() {
  return (
    <LoadingRegion label="Loading your repositories" className="mt-10">
      <Skeleton className="h-10 w-full" />
      {[0, 1, 2].map((row) => (
        <div
          key={row}
          className="flex items-center gap-6 border-b border-rule py-5"
        >
          <Skeleton className="h-5 w-56" />
          <Skeleton className="h-4 w-24" />
          <Skeleton className="ml-auto h-4 w-32" />
        </div>
      ))}
    </LoadingRegion>
  );
}

function QuotaNotice({ repos }: { repos: readonly RepoListItem[] }) {
  const waiting = repos.filter(
    (r) => repoState(r).kind === "waiting_for_quota",
  );
  if (waiting.length === 0) return null;
  const names = waiting.map((r) => `${r.owner}/${r.name}`);
  const subject =
    names.length === 1 ? `${names[0]} is` : `${names.join(", ")} are`;
  return (
    <Notice tone="warn" className="mt-8">
      {subject} waiting for free-tier API quota. Embedding resumes
      automatically, so you can leave this page.
    </Notice>
  );
}

export function Dashboard() {
  const repos = useRepos();
  const remove = useRemoveRepo();
  const [url, setUrl] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const [removingId, setRemovingId] = useState<number | null>(null);

  const items = repos.data?.items ?? [];
  const total = repos.data?.total ?? 0;
  const empty = repos.isSuccess && items.length === 0;
  const form = (
    <AddRepoForm value={url} onValueChange={setUrl} inputRef={input} />
  );

  function onRemove(repo: RepoListItem) {
    setRemovingId(repo.id);
    remove.mutate(repo.id, { onSettled: () => setRemovingId(null) });
  }

  return (
    <>
      <div className="flex flex-col gap-6 lg:flex-row lg:items-start lg:justify-between">
        <h1 className="font-heading text-title">Repositories</h1>
        {empty ? null : form}
      </div>

      {empty ? <div className="mt-8">{form}</div> : null}

      {remove.isError ? (
        <Notice
          tone="bad"
          title="Could not remove the repository"
          className="mt-8"
        >
          {describeError(remove.error)}
        </Notice>
      ) : null}

      {repos.isPending ? <ListSkeleton /> : null}

      {repos.isError ? (
        <Notice
          tone="bad"
          title="Could not load your repositories"
          className="mt-8"
        >
          <p>{describeError(repos.error)}</p>
          <Button
            variant="secondary"
            className="mt-3"
            pending={repos.isFetching}
            pendingLabel="Retrying…"
            onClick={() => void repos.refetch()}
          >
            Try again
          </Button>
        </Notice>
      ) : null}

      {empty ? (
        <EmptyState
          onPick={(example) => {
            setUrl(example);
            input.current?.focus();
          }}
        />
      ) : null}

      {repos.isSuccess && items.length > 0 ? (
        <>
          <QuotaNotice repos={items} />
          <div className="mt-8">
            <RepoTable
              repos={items}
              removingId={removingId}
              onRemove={onRemove}
            />
          </div>
          {total > items.length ? (
            <p className="mt-4 text-sm text-muted">
              Showing the {items.length} most recent of {total} repositories.
            </p>
          ) : null}
        </>
      ) : null}
    </>
  );
}
