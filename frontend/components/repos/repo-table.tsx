"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Table, Td, Th } from "@/components/ui/table";
import type { RepoListItem } from "@/lib/api/types";
import { formatCount, timeAgo } from "@/lib/format";
import {
  languageName,
  repoState,
  stateMessage,
  type RepoState,
} from "@/lib/repos/status";
import { RepoStatus } from "./repo-status";

const DASH = "–";

function updatedText(repo: RepoListItem, state: RepoState): string {
  if (state.kind === "too_large" || state.kind === "failed")
    return "Not indexed";
  if (state.kind === "working" || state.kind === "waiting_for_quota") {
    return `Started ${timeAgo(repo.created_at)}`;
  }
  return timeAgo(repo.indexed_at ?? repo.created_at);
}

type RowProps = {
  repo: RepoListItem;
  removing: boolean;
  onRemove: (repo: RepoListItem) => void;
};

function RepoRow({ repo, removing, onRemove }: RowProps) {
  const [confirming, setConfirming] = useState(false);
  const removeButton = useRef<HTMLButtonElement>(null);
  const state = repoState(repo);
  const fullName = `${repo.owner}/${repo.name}`;
  const hasIndex =
    state.kind === "ready" ||
    state.kind === "working" ||
    state.kind === "waiting_for_quota";
  const description = stateMessage(state) ?? repo.description;
  const problem = state.kind === "failed" || state.kind === "too_large";

  return (
    <tr>
      <Td className="min-w-64">
        <Link
          href={`/repos/${repo.id}`}
          className="break-all rounded-chip font-mono font-medium underline decoration-1 underline-offset-4"
        >
          {fullName}
        </Link>
        {description ? (
          <p
            className={
              problem ? "mt-1 max-w-md text-ink" : "mt-1 max-w-md text-muted"
            }
          >
            {description}
          </p>
        ) : null}
      </Td>
      <Td className="min-w-44">
        <RepoStatus state={state} name={fullName} />
      </Td>
      <Td className="whitespace-nowrap text-muted">
        {repo.languages.length && hasIndex
          ? repo.languages.map(languageName).join(", ")
          : DASH}
      </Td>
      <Td numeric>{hasIndex ? formatCount(repo.file_count) : DASH}</Td>
      <Td numeric>{hasIndex ? formatCount(repo.chunk_count) : DASH}</Td>
      <Td className="whitespace-nowrap text-muted">
        {updatedText(repo, state)}
      </Td>
      <Td className="min-w-40 text-right">
        {confirming ? (
          <div
            className="flex flex-col items-end gap-2"
            role="group"
            aria-label={`Remove ${fullName}`}
          >
            <p className="text-sm">Remove from your list?</p>
            <div className="flex gap-2">
              <Button
                variant="secondary"
                pending={removing}
                pendingLabel="Removing"
                onClick={() => onRemove(repo)}
                aria-label={`Confirm removing ${fullName}`}
              >
                Remove
              </Button>
              <Button
                variant="secondary"
                onClick={() => {
                  setConfirming(false);
                  requestAnimationFrame(() => removeButton.current?.focus());
                }}
              >
                Keep
              </Button>
            </div>
          </div>
        ) : (
          <Button
            ref={removeButton}
            variant="secondary"
            onClick={() => setConfirming(true)}
            aria-label={`Remove ${fullName} from my list`}
          >
            Remove
          </Button>
        )}
      </Td>
    </tr>
  );
}

type RepoTableProps = {
  repos: readonly RepoListItem[];
  removingId: number | null;
  onRemove: (repo: RepoListItem) => void;
};

export function RepoTable({ repos, removingId, onRemove }: RepoTableProps) {
  return (
    <Table caption="Your repositories">
      <thead>
        <tr>
          <Th>Repository</Th>
          <Th>Status</Th>
          <Th>Languages</Th>
          <Th numeric>Files</Th>
          <Th numeric>Chunks</Th>
          <Th>Updated</Th>
          <Th>
            <span className="sr-only">Actions</span>
          </Th>
        </tr>
      </thead>
      <tbody>
        {repos.map((repo) => (
          <RepoRow
            key={repo.id}
            repo={repo}
            removing={removingId === repo.id}
            onRemove={onRemove}
          />
        ))}
      </tbody>
    </Table>
  );
}
