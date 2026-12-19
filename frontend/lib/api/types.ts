import type { components } from "./schema";

type Schemas = components["schemas"];

export type User = Schemas["UserOut"];
export type Repo = Schemas["RepoOut"];
export type RepoListItem = Schemas["RepoListItem"];
export type RepoStatus = Schemas["RepoStatus"];
export type Job = Schemas["JobOut"];
export type JobStage = Schemas["JobStage"];
export type Page<T> = {
  items: T[];
  total: number;
  limit: number;
  offset: number;
};
export type ImportResponse = Schemas["ImportResponse"];
export type Tree = Schemas["TreeOut"];
export type TreeNode = Schemas["TreeNode"];
export type FileContent = Schemas["FileOut"];
export type Graph = Schemas["GraphOut"];
export type GraphNode = Schemas["GraphNode"];
export type GraphEdge = Schemas["GraphEdge"];
export type Architecture = Schemas["ArchitectureOut"];
export type Summary = Schemas["SummaryOut"];
export type Analysis = Schemas["AnalysisOut"];
export type AnalysisRun = Schemas["AnalysisRunOut"];
export type Explanation = Schemas["ExplainOut"];
export type ChatSession = Schemas["ChatSessionOut"];
export type ChatMessage = Schemas["ChatMessageOut"];
export type ChatHistory = Schemas["ChatHistoryOut"];
export type Citation = Schemas["CitationOut"];

export type ChatTokenEvent = Schemas["TokenEvent"];
export type ChatCitationsEvent = Schemas["CitationsEvent"];
export type ChatDoneEvent = Schemas["DoneEvent"];
export type ChatErrorEvent = Schemas["ErrorEvent"];
