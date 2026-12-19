import { apiJson } from "./client";
import type {
  Analysis,
  AnalysisRun,
  Architecture,
  ChatHistory,
  ChatSession,
  Explanation,
  FileContent,
  Graph,
  ImportResponse,
  Job,
  Page,
  Repo,
  RepoListItem,
  Summary,
  Tree,
  User,
} from "./types";

const repoPath = (repoId: number) => `/api/v1/repos/${repoId}`;

export type GraphOptions = {
  depth?: number;
  /** Folders to show as single files. "(root)" is allowed. */
  expand?: readonly string[];
  external?: boolean;
};

/** One function per endpoint the app uses. Components call these, never `fetch`. */
export const api = {
  me: () => apiJson<User>("/api/v1/me"),

  listRepos: (params: { limit?: number; offset?: number } = {}) =>
    apiJson<Page<RepoListItem>>("/api/v1/repos", { query: params }),
  addRepo: (url: string) =>
    apiJson<ImportResponse>("/api/v1/repos", { method: "POST", json: { url } }),
  removeRepo: (repoId: number) =>
    apiJson<void>(repoPath(repoId), { method: "DELETE" }),
  getRepo: (repoId: number) => apiJson<Repo>(repoPath(repoId)),
  getJob: (jobId: number) => apiJson<Job>(`/api/v1/jobs/${jobId}`),

  getSummary: (repoId: number) =>
    apiJson<Summary>(`${repoPath(repoId)}/summary`),
  getTree: (repoId: number) => apiJson<Tree>(`${repoPath(repoId)}/tree`),
  getFile: (repoId: number, path: string) =>
    apiJson<FileContent>(`${repoPath(repoId)}/files`, { query: { path } }),
  getGraph: (repoId: number, options: GraphOptions = {}) =>
    apiJson<Graph>(`${repoPath(repoId)}/graph`, { query: { ...options } }),
  getArchitecture: (repoId: number) =>
    apiJson<Architecture>(`${repoPath(repoId)}/architecture`),
  getAnalysis: (repoId: number) =>
    apiJson<Analysis>(`${repoPath(repoId)}/analysis`),
  runAnalysis: (repoId: number) =>
    apiJson<AnalysisRun>(`${repoPath(repoId)}/analysis`, { method: "POST" }),
  explainFile: (repoId: number, path: string) =>
    apiJson<Explanation>(`${repoPath(repoId)}/explain`, {
      method: "POST",
      json: { path },
    }),

  listChatSessions: (
    repoId: number,
    params: { limit?: number; offset?: number } = {},
  ) =>
    apiJson<Page<ChatSession>>(`${repoPath(repoId)}/chat/sessions`, {
      query: params,
    }),
  getChatHistory: (repoId: number, sessionId: number) =>
    apiJson<ChatHistory>(
      `${repoPath(repoId)}/chat/sessions/${sessionId}/messages`,
    ),
};

/** Query keys, so a mutation can invalidate exactly what it changed. */
export const queryKeys = {
  repos: ["repos"] as const,
  repo: (repoId: number) => ["repos", repoId] as const,
  job: (jobId: number) => ["jobs", jobId] as const,
  summary: (repoId: number) => ["repos", repoId, "summary"] as const,
  tree: (repoId: number) => ["repos", repoId, "tree"] as const,
  file: (repoId: number, path: string) =>
    ["repos", repoId, "file", path] as const,
  graph: (repoId: number, options: GraphOptions) =>
    ["repos", repoId, "graph", options] as const,
  architecture: (repoId: number) => ["repos", repoId, "architecture"] as const,
  analysis: (repoId: number) => ["repos", repoId, "analysis"] as const,
  chatSessions: (repoId: number) => ["repos", repoId, "chat"] as const,
  chatHistory: (repoId: number, sessionId: number) =>
    ["repos", repoId, "chat", sessionId] as const,
};
