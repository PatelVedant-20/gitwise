"use client";

import { useQuery } from "@tanstack/react-query";
import { api, queryKeys } from "@/lib/api/endpoints";

export function useTree(repoId: number) {
  return useQuery({
    queryKey: queryKeys.tree(repoId),
    queryFn: () => api.getTree(repoId),
    staleTime: 5 * 60_000,
  });
}
