"use client";

import Link from "next/link";
import { Notice } from "@/components/ui/notice";
import { StatusDot } from "@/components/ui/status-dot";
import type { RepoListItem } from "@/lib/api/types";
import { timeAgo } from "@/lib/format";
import { repoState, stageLabel, type RepoState } from "@/lib/repos/status";
import type { LiveMode } from "@/lib/repos/use-repo";

function StatusText({ state }: { state: RepoState }) {
  switch (state.kind) {
    case "ready":
      return <StatusDot tone="ok">Ready</StatusDot>;
    case "too_large":
      return <StatusDot tone="bad">Too large</StatusDot>;
    case "failed":
      return (
        <StatusDot tone="bad">
          {state.browsable ? "Search unavailable" : "Failed"}
        </StatusDot>
      );
    case "waiting_for_quota":
      return <StatusDot tone="warn">Waiting for quota</StatusDot>;
    case "working":
      return <StatusDot tone="neutral">{stageLabel(state.stage)}</StatusDot>;
  }
}

function Progress({ state, name }: { state: RepoState; name: string }) {
  if (state.kind !== "working" && state.kind !== "waiting_for_quota")
    return null;
  const label =
    state.kind === "working"
      ? stageLabel(state.stage)
      : "Embedding paused for quota";
  return (
    <div className="mt-6 max-w-xl">
      <div className="flex items-center gap-3">
        <div
          role="progressbar"
          aria-label={`${name} indexing progress`}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={state.progress}
          aria-valuetext={`${label}, ${state.progress}%`}
          className="h-1.5 flex-1 overflow-hidden rounded-full bg-rule"
        >
          <div
            className="h-full bg-ink"
            style={{ width: `${state.progress}%` }}
          />
        </div>
        <span
          aria-hidden="true"
          className="w-10 text-right tabular-nums font-medium"
        >
          {state.progress}%
        </span>
      </div>
      {/* Announced when the stage changes, not on every percent. */}
      <p role="status" className="mt-2 text-sm text-muted">
        {label}
        {state.browsable
          ? ". You can browse the files while this finishes."
          : "."}
      </p>
    </div>
  );
}

type Props = { repo: RepoListItem; mode: LiveMode };

/** Name, status, commit and age, plus a progress bar or a notice while there is something to say. */
export function RepoHeader({ repo, mode }: Props) {
  const state = repoState(repo);
  const name = `${repo.owner}/${repo.name}`;
  const when = repo.indexed_at
    ? `Indexed ${timeAgo(repo.indexed_at)}`
    : `Started ${timeAgo(repo.created_at)}`;

  return (
    <div className="pt-10 sm:pt-12">
      <p className="text-sm">
        <Link
          href="/repos"
          className="inline-block rounded-chip py-1 text-muted underline underline-offset-4"
        >
          All repositories
        </Link>
      </p>
      <div className="mt-4 flex flex-wrap items-baseline gap-x-6 gap-y-2">
        <h1 className="break-all font-heading text-title">
          {repo.owner} / {repo.name}
        </h1>
        <div className="flex flex-wrap items-center gap-x-5 gap-y-1 text-muted">
          <span className="font-medium">
            <StatusText state={state} />
          </span>
          <span className="font-mono text-sm" title={repo.commit_sha}>
            {repo.commit_sha.slice(0, 7)}
          </span>
          <span>{when}</span>
        </div>
      </div>

      <Progress state={state} name={name} />
      {mode === "polling" ? (
        <p className="mt-2 text-sm text-muted">
          Live updates are unavailable, so this page checks for progress every
          few seconds.
        </p>
      ) : null}

      {state.kind === "waiting_for_quota" ? (
        <Notice tone="warn" className="mt-6">
          Waiting for free-tier API quota. Embedding resumes automatically, so
          you can leave this page.
        </Notice>
      ) : null}
      {state.kind === "too_large" ? (
        <Notice
          tone="bad"
          title="This repository is too large"
          className="mt-6"
        >
          {state.message}
        </Notice>
      ) : null}
      {state.kind === "failed" ? (
        <Notice
          tone="bad"
          title={
            state.browsable ? "Search could not be prepared" : "Indexing failed"
          }
          className="mt-6"
        >
          {state.message}
        </Notice>
      ) : null}
    </div>
  );
}
