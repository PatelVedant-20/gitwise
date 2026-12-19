"use client";

import { createContext, useContext } from "react";
import type { RepoListItem } from "@/lib/api/types";
import type { LiveMode } from "@/lib/repos/use-repo";

type RepoContextValue = { repo: RepoListItem; mode: LiveMode };

const RepoContext = createContext<RepoContextValue | null>(null);

export const RepoProvider = RepoContext.Provider;

/** The repository the current page belongs to. Only valid below the repository layout. */
export function useRepoContext(): RepoContextValue {
  const value = useContext(RepoContext);
  if (!value)
    throw new Error(
      "useRepoContext must be used inside the repository layout.",
    );
  return value;
}
