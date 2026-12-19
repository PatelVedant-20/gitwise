import type { RepoListItem } from "@/lib/api/types";
import { repoState, stageLabel } from "./status";

export type Section = "overview" | "chat" | "files" | "graph" | "analysis";

export const SECTIONS: readonly { id: Section; label: string; href: string }[] =
  [
    { id: "overview", label: "Overview", href: "" },
    { id: "chat", label: "Chat", href: "/chat" },
    { id: "files", label: "Files", href: "/files" },
    { id: "graph", label: "Graph", href: "/graph" },
    { id: "analysis", label: "Analysis", href: "/analysis" },
  ];

export type Availability =
  | { available: true }
  | {
      available: false;
      tone: "info" | "warn" | "bad";
      title: string;
      message: string;
    };

const percent = (n: number) => `${n}%`;

/**
 * Whether a section can be used yet, and if not, what to tell the person.
 * Files, graph and analysis need the code parsed (status ready); chat also needs the
 * embeddings, because answers are retrieved from them.
 */
export function availability(
  repo: RepoListItem,
  section: Section,
): Availability {
  if (section === "overview") return { available: true };
  const state = repoState(repo);
  const needsEmbeddings = section === "chat";

  switch (state.kind) {
    case "ready":
      return { available: true };
    case "too_large":
      return {
        available: false,
        tone: "bad",
        title: "This repository is too large",
        message: state.message,
      };
    case "failed":
      if (state.browsable && !needsEmbeddings) return { available: true };
      return {
        available: false,
        tone: "bad",
        title:
          needsEmbeddings && state.browsable
            ? "Chat is not available"
            : "Indexing failed",
        message: state.message,
      };
    case "waiting_for_quota":
      if (!needsEmbeddings && state.browsable) return { available: true };
      return {
        available: false,
        tone: "warn",
        title: "Waiting for free-tier API quota",
        message: needsEmbeddings
          ? "Chat opens once embedding finishes. It resumes automatically, so you can leave this page."
          : "This opens once the code is parsed.",
      };
    case "working":
      if (!needsEmbeddings && state.browsable) return { available: true };
      return {
        available: false,
        tone: "info",
        title:
          needsEmbeddings && state.browsable
            ? "Chat opens when embedding finishes"
            : "Still indexing",
        message:
          needsEmbeddings && state.browsable
            ? `Embedding is at ${percent(state.progress)}. You can browse the files meanwhile.`
            : `${stageLabel(state.stage)} (${percent(state.progress)}). This opens when parsing finishes.`,
      };
  }
}
