"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef } from "react";
import { api, queryKeys } from "@/lib/api/endpoints";
import { isSettled, pollDelay, progressSignature, repoState } from "./status";

export const REPO_PAGE_SIZE = 100;

/** The signed-in person's repositories, polled with backoff while any is still being indexed. */
export function useRepos() {
  // The interval function can be called many times per fetch (every render asks), so the
  // backoff is advanced only when a new result has arrived.
  const memo = useRef({ updates: -1, signature: "", unchanged: 0, delay: 0 });

  return useQuery({
    queryKey: queryKeys.repos,
    queryFn: () => api.listRepos({ limit: REPO_PAGE_SIZE }),
    refetchInterval: (query) => {
      const items = query.state.data?.items;
      const state = memo.current;
      if (!items || items.every(isSettled)) {
        memo.current = { updates: -1, signature: "", unchanged: 0, delay: 0 };
        return false;
      }
      if (state.updates === query.state.dataUpdateCount && state.delay > 0)
        return state.delay;

      const signature = progressSignature(items);
      const unchanged = signature === state.signature ? state.unchanged + 1 : 0;
      const waiting = items.some(
        (r) => repoState(r).kind === "waiting_for_quota",
      );
      const delay = pollDelay(unchanged, waiting);
      memo.current = {
        updates: query.state.dataUpdateCount,
        signature,
        unchanged,
        delay,
      };
      return delay;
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
