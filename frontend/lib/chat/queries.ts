"use client";

import { useQuery } from "@tanstack/react-query";
import { api, queryKeys } from "@/lib/api/endpoints";

export const SESSION_PAGE_SIZE = 50;

export function useChatSessions(repoId: number) {
  return useQuery({
    queryKey: queryKeys.chatSessions(repoId),
    queryFn: () => api.listChatSessions(repoId, { limit: SESSION_PAGE_SIZE }),
  });
}

export function useChatHistory(repoId: number, sessionId: number | null) {
  return useQuery({
    queryKey: queryKeys.chatHistory(repoId, sessionId ?? 0),
    queryFn: () => api.getChatHistory(repoId, sessionId as number),
    enabled: sessionId !== null,
  });
}

/** A whole file, cached, so every citation into it is one request. */
export function useFileContent(repoId: number, path: string | null) {
  return useQuery({
    queryKey: queryKeys.file(repoId, path ?? ""),
    queryFn: () => api.getFile(repoId, path as string),
    enabled: path !== null,
    staleTime: 5 * 60_000,
  });
}
