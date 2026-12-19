"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError } from "@/lib/api/error";
import { api } from "@/lib/api/endpoints";
import { formatWait } from "@/lib/format";

export const explainKey = (repoId: number, path: string) =>
  ["repos", repoId, "explain", path] as const;

/** A plain-words reason an explanation could not be made. Never the server's own wording. */
export function explainErrorMessage(error: unknown): string {
  if (!(error instanceof ApiError)) return "Something went wrong. Try again.";
  switch (error.status) {
    case 0:
      return "Could not reach GitWise. Check your connection and try again.";
    case 404:
      return "This file is not in the index, so it cannot be explained. Binary files and files over the size limit are skipped.";
    case 422:
      return "This file cannot be explained. Its text may be empty or not readable.";
    case 429:
      return error.retryAfterSeconds
        ? `You have asked for several explanations in a short time. Try again in ${formatWait(error.retryAfterSeconds)}.`
        : "You have asked for several explanations in a short time. Try again shortly.";
    case 503:
      return "The AI service is not available right now. Try again in a minute.";
    default:
      return "The explanation could not be made. Try again.";
  }
}

/**
 * An explanation of one file, asked for on request, never on its own. The answer is kept in the
 * query cache, so coming back to a file shows it at once and costs no request. The server also
 * keeps it, so it is the same text each time.
 */
export function useExplain(repoId: number, path: string) {
  const [requested, setRequested] = useState<string | null>(null);
  const query = useQuery({
    queryKey: explainKey(repoId, path),
    queryFn: () => api.explainFile(repoId, path),
    enabled: requested === path,
    staleTime: Infinity,
    gcTime: 30 * 60_000,
    retry: false,
  });
  return {
    data: query.data,
    error: query.isError ? query.error : null,
    loading: requested === path && query.isFetching,
    ask: () => {
      if (query.isError) void query.refetch();
      else setRequested(path);
    },
  };
}
