"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef } from "react";
import { api, queryKeys } from "@/lib/api/endpoints";
import {
  backoffStep,
  isSettled,
  NO_BACKOFF,
  progressSignature,
  repoState,
  type Backoff,
} from "./status";

export const REPO_PAGE_SIZE = 100;

/** The signed-in person's repositories, polled with backoff while any is still being indexed. */
export function useRepos() {
  const memo = useRef<Backoff>(NO_BACKOFF);

  return useQuery({
    queryKey: queryKeys.repos,
    queryFn: () => api.listRepos({ limit: REPO_PAGE_SIZE }),
    refetchInterval: (query) => {
      const items = query.state.data?.items;
      if (!items || items.every(isSettled)) {
        memo.current = NO_BACKOFF;
        return false;
      }
      const waiting = items.some(
        (r) => repoState(r).kind === "waiting_for_quota",
      );
      memo.current = backoffStep(
        memo.current,
        query.state.dataUpdateCount,
        progressSignature(items),
        waiting,
      );
      return memo.current.delay;
    },
  });
}

export function useAddRepo() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (url: string) => api.addRepo(url),
    onSuccess: () => client.invalidateQueries({ queryKey: queryKeys.repos }),
  });
}

export function useRemoveRepo() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (repoId: number) => api.removeRepo(repoId),
    onSuccess: () => client.invalidateQueries({ queryKey: queryKeys.repos }),
  });
}
