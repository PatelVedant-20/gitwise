"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, queryKeys } from "@/lib/api/endpoints";
import type { Analysis } from "@/lib/api/types";
import { pollInterval } from "./derive";

/** The analysis, asked again every few seconds while a run is going. Shares the Overview's cache entry. */
export function useAnalysisPage(repoId: number) {
  return useQuery({
    queryKey: queryKeys.analysis(repoId),
    queryFn: () => api.getAnalysis(repoId),
    refetchInterval: (query) => pollInterval(query.state.data),
  });
}

/** Starts a new run. The answer says it is running, which turns polling on. */
export function useRerun(repoId: number) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => api.runAnalysis(repoId),
    onSuccess: (data) => {
      client.setQueryData<Analysis>(queryKeys.analysis(repoId), (old) =>
        old ? { ...old, run: data.run } : old,
      );
      void client.invalidateQueries({ queryKey: queryKeys.analysis(repoId) });
    },
  });
}
