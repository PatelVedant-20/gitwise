import type { Architecture, RepoListItem, Summary } from "@/lib/api/types";
import { languageName, repoState } from "./status";

export type TextPart = { code: boolean; text: string };

/** Splits `like this` into code and plain parts. An unmatched backtick stays plain text. */
export function splitInlineCode(text: string): TextPart[] {
  const parts: TextPart[] = [];
  const pattern = /`([^`\n]+)`/g;
  let last = 0;
  for (const match of text.matchAll(pattern)) {
    if (match.index > last)
      parts.push({ code: false, text: text.slice(last, match.index) });
    parts.push({ code: true, text: match[1] });
    last = match.index + match[0].length;
  }
  if (last < text.length) parts.push({ code: false, text: text.slice(last) });
  return parts;
}

export const paragraphs = (text: string): string[] =>
  text
    .split(/\n\s*\n/)
    .map((p) => p.replace(/\s*\n\s*/g, " ").trim())
    .filter(Boolean);

/** Languages, then frameworks, then tools, each once: ["Python", "Flask 3.0", "pytest"]. */
export function stackItems(stack: Summary["stack"]): string[] {
  if (!stack) return [];
  const seen = new Set<string>();
  const items: string[] = [];
  const add = (label: string) => {
    const key = label.toLowerCase();
    if (!seen.has(key)) {
      seen.add(key);
      items.push(label);
    }
  };
  for (const language of stack.languages) add(languageName(language.name));
  for (const item of [...stack.frameworks, ...stack.tools]) {
    add(item.version ? `${item.name} ${item.version}` : item.name);
  }
  return items;
}

export type KeyFile = { path: string; group: string };

/**
 * The files most others import, one per module group first (largest groups first), then more
 * from the same groups, up to `limit`. The group's label says where the file lives.
 */
export function keyFiles(
  architecture: Architecture | undefined,
  limit = 6,
): KeyFile[] {
  if (!architecture) return [];
  const groups = [...architecture.groups].sort((a, b) => b.loc - a.loc);
  const picked: KeyFile[] = [];
  const seen = new Set<string>();
  for (let round = 0; picked.length < limit; round++) {
    let any = false;
    for (const group of groups) {
      const path = group.key_files[round];
      if (path === undefined) continue;
      any = true;
      if (seen.has(path) || picked.length >= limit) continue;
      seen.add(path);
      picked.push({ path, group: group.label });
    }
    if (!any) break;
  }
  return picked;
}

const base = (path: string) => path.slice(path.lastIndexOf("/") + 1);

/** Three questions to start a chat with. One names a real key file when there is one. */
export function suggestions(files: readonly KeyFile[]): string[] {
  return [
    "What does this repository do?",
    files[0]
      ? `What does ${base(files[0].path)} do?`
      : "How do I run and test it?",
    "Which files change most often?",
  ];
}

export type StepState = "done" | "active" | "pending" | "paused" | "failed";
export type ChecklistItem = { id: string; label: string; state: StepState };

const ORDER = [
  "queued",
  "downloading",
  "parsing",
  "embedding",
  "summarizing",
  "done",
] as const;

/**
 * The index status list, from the job stage. Returns null when the import failed before the
 * code was parsed, because then no step can be told apart from the others.
 */
export function indexChecklist(
  repo: RepoListItem,
  summaryReady: boolean,
): ChecklistItem[] | null {
  const state = repoState(repo);
  if (state.kind === "failed" && !state.browsable) return null;
  if (state.kind === "too_large") return null;

  const finished = state.kind === "ready" || state.kind === "failed";
  const stage =
    repo.job?.stage ?? (repo.status === "ready" ? "done" : "queued");
  const at =
    stage === "failed" ? ORDER.indexOf("embedding") : ORDER.indexOf(stage);
  const step = (index: number): StepState =>
    finished || at > index ? "done" : at === index ? "active" : "pending";

  const download = step(ORDER.indexOf("downloading"));
  const parse = step(ORDER.indexOf("parsing"));
  let embed: StepState = step(ORDER.indexOf("embedding"));
  if (state.kind === "waiting_for_quota") embed = "paused";
  if (state.kind === "failed") embed = "failed";
  const progress =
    state.kind === "working" && state.stage === "embedding"
      ? ` (${state.progress}%)`
      : "";

  return [
    { id: "download", label: "Downloaded and filtered", state: download },
    {
      id: "parse",
      label:
        parse === "done"
          ? `Parsed into ${repo.chunk_count.toLocaleString("en")} chunks`
          : "Parsed into chunks",
      state: parse,
    },
    {
      id: "embed",
      label:
        embed === "paused"
          ? "Embedding paused for quota"
          : embed === "failed"
            ? "Embedding failed"
            : embed === "done"
              ? "Embedded"
              : `Embedding${progress}`,
      state: embed,
    },
    {
      id: "summary",
      label: summaryReady ? "Summary written" : "Summary",
      state: summaryReady
        ? "done"
        : at >= ORDER.indexOf("summarizing") && !finished
          ? "active"
          : "pending",
    },
  ];
}
