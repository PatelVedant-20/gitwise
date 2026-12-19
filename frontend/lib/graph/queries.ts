"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { api, queryKeys, type GraphOptions } from "@/lib/api/endpoints";

export function useGraph(repoId: number, options: GraphOptions) {
  return useQuery({
    queryKey: queryKeys.graph(repoId, options),
    queryFn: () => api.getGraph(repoId, options),
    staleTime: 5 * 60_000,
    // While a different depth or expansion loads, keep showing the current graph.
    placeholderData: keepPreviousData,
  });
}
