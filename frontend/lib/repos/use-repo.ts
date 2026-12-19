"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api, queryKeys } from "@/lib/api/endpoints";
import type { RepoListItem } from "@/lib/api/types";
import { followJob, isFinalStage, type ProgressEvent } from "./follow-job";
import {
  backoffStep,
  isSettled,
  NO_BACKOFF,
  repoState,
  type Backoff,
} from "./status";

/** How updates arrive: live over the event stream, or by asking every few seconds. */
export type LiveMode = "idle" | "connecting" | "live" | "polling";

const TOO_LARGE = "repo_too_large";

/** Puts a progress event into the cached repository, so every view updates at once. */
export function applyProgress(
  repo: RepoListItem,
  event: ProgressEvent,
): RepoListItem {
  if (!repo.job) return repo;
  return {
    ...repo,
    job: {
      ...repo.job,
      stage: event.stage,
      progress: event.progress,
      error_code: event.error_code,
      error: event.error,
      chunks_embedded: event.chunks_embedded ?? repo.job.chunks_embedded,
      chunks_to_embed: event.chunks_to_embed ?? repo.job.chunks_to_embed,
      too_large: event.error_code === TOO_LARGE,
    },
  };
}

/**
 * One repository, kept current while it is being indexed. The event stream carries progress.
 * A change of stage refetches the repository, since its status and counts come from the API,
 * and if the stream cannot be kept up the repository is polled with backoff instead.
 */
export function useRepo(repoId: number | null) {
  const client = useQueryClient();
  const [mode, setMode] = useState<LiveMode>("idle");
  const memo = useRef<Backoff>(NO_BACKOFF);
  const enabled = repoId !== null;

  const query = useQuery({
    queryKey: queryKeys.repo(repoId ?? 0),
    queryFn: () => api.getRepo(repoId as number),
    enabled,
    refetchInterval: (q) => {
      const repo = q.state.data;
      if (!repo || isSettled(repo)) {
        memo.current = NO_BACKOFF;
        return false;
      }
      // With a job to follow, the stream does the work; poll only once it has given up.
      if (repo.job && mode !== "polling") return false;
      memo.current = backoffStep(
        memo.current,
        q.state.dataUpdateCount,
        `${repo.status}:${repo.job?.stage}:${repo.job?.progress}:${repo.job?.error_code}:${repo.job?.chunks_embedded}`,
        repoState(repo).kind === "waiting_for_quota",
      );
      return memo.current.delay;
    },
  });

  const jobId = query.data?.job?.id ?? null;
  const following = query.data
    ? !isSettled(query.data) && jobId !== null
    : false;

  useEffect(() => {
    if (!enabled || !following || jobId === null) return;
    const controller = new AbortController();
    const key = queryKeys.repo(repoId);
    let stage: string | undefined =
      client.getQueryData<RepoListItem>(key)?.job?.stage;
    // Reflect "connecting" in an async callback so the effect itself does not set state.
    const connecting = setTimeout(
      () => setMode((m) => (m === "live" ? m : "connecting")),
      0,
    );

    void followJob({
      jobId,
      signal: controller.signal,
      onConnected: () => setMode("live"),
      onEvent: (event) => {
        client.setQueryData<RepoListItem>(key, (old) =>
          old ? applyProgress(old, event) : old,
        );
        if (event.stage !== stage || isFinalStage(event.stage)) {
          stage = event.stage;
          void client.invalidateQueries({ queryKey: key });
          void client.invalidateQueries({
            queryKey: queryKeys.repos,
            exact: true,
          });
        }
      },
      onGiveUp: () => setMode("polling"),
    });

    return () => {
      clearTimeout(connecting);
      controller.abort();
    };
  }, [client, enabled, following, jobId, repoId]);

  // Not following (settled, or no job yet): the mode is whatever the repository implies.
  const effective: LiveMode = following ? mode : "idle";
  return { ...query, mode: effective };
}
