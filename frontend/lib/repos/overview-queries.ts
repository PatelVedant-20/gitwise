"use client";

import { useQuery } from "@tanstack/react-query";
import { api, queryKeys } from "@/lib/api/endpoints";

/** The summary, stack and run steps. Always asked for: a missing summary is a normal answer. */
export function useSummary(repoId: number) {
  return useQuery({
    queryKey: queryKeys.summary(repoId),
    queryFn: () => api.getSummary(repoId),
  });
}

/** Module groups and their key files. Needs the code parsed. */
export function useArchitecture(repoId: number, enabled: boolean) {
  return useQuery({
    queryKey: queryKeys.architecture(repoId),
    queryFn: () => api.getArchitecture(repoId),
    enabled,
  });
}

/** The commit count comes from here. Its absence never blocks the overview. */
export function useAnalysis(repoId: number, enabled: boolean) {
  return useQuery({
    queryKey: queryKeys.analysis(repoId),
    queryFn: () => api.getAnalysis(repoId),
    enabled,
  });
}
