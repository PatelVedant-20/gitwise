import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import type { JobStage, RepoListItem } from "@/lib/api/types";

/** Renders with a fresh query client that never retries and never caches between tests. */
export function renderWithClient(ui: ReactElement) {
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false, gcTime: 0 },
      mutations: { retry: false },
    },
  });
  return {
    client,
    ...render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>),
  };
}

type RepoOverrides = Partial<Omit<RepoListItem, "job">> & {
  job?: Partial<NonNullable<RepoListItem["job"]>> | null;
};

let nextId = 1;

export function makeRepo(overrides: RepoOverrides = {}): RepoListItem {
  const id = overrides.id ?? nextId++;
  const { job, ...rest } = overrides;
  const base: RepoListItem = {
    id,
    owner: "example",
    name: "sample",
    default_branch: "main",
    commit_sha: "a1b2c3d4e5f6",
    status: "ready",
    size_kb: 120,
    file_count: 14,
    indexed_at: new Date(Date.now() - 5 * 60_000).toISOString(),
    created_at: new Date(Date.now() - 10 * 60_000).toISOString(),
    job: {
      id: id * 10,
      repo_id: id,
      stage: "done" as JobStage,
      progress: 100,
      error_code: null,
      error: null,
      too_large: false,
    },
    chunk_count: 31,
    languages: ["python", "typescript"],
    description:
      "Order-pricing service with a Python API and a TypeScript client.",
    ...rest,
  };
  if (job === null) return { ...base, job: null };
  if (job) return { ...base, job: { ...base.job!, ...job } };
  return base;
}
