import type { Job, JobStage, RepoListItem } from "@/lib/api/types";

export const WAITING_FOR_QUOTA = "waiting_for_quota";

/** Chunks that have a vector out of the chunks that will get one. */
export type ChunkProgress = { embedded: number; total: number };

export type RepoState =
  | { kind: "ready" }
  | {
      kind: "working";
      stage: JobStage;
      progress: number;
      browsable: boolean;
      chunks: ChunkProgress | null;
    }
  | {
      kind: "waiting_for_quota";
      progress: number;
      browsable: boolean;
      chunks: ChunkProgress | null;
      /** The server's own words, with the limit that ran out and when it resumes. */
      message: string | null;
    }
  | { kind: "too_large"; message: string }
  | { kind: "failed"; message: string; browsable: boolean };

const STAGE_LABEL: Record<JobStage, string> = {
  queued: "Queued",
  downloading: "Downloading",
  parsing: "Parsing",
  embedding: "Embedding",
  summarizing: "Summarizing",
  done: "Ready",
  failed: "Failed",
};

export const stageLabel = (stage: JobStage): string => STAGE_LABEL[stage];

const clamp = (n: number) => Math.min(100, Math.max(0, Math.round(n)));

const format = (n: number) => n.toLocaleString("en-US");

/** "412 of 900 chunks", or null before embedding has counted anything. */
export function chunkProgress(
  job: Job | null | undefined,
): ChunkProgress | null {
  const embedded = job?.chunks_embedded;
  const total = job?.chunks_to_embed;
  if (typeof embedded !== "number" || typeof total !== "number") return null;
  if (total <= 0) return null;
  return { embedded: Math.min(embedded, total), total };
}

export const chunkText = (chunks: ChunkProgress): string =>
  `${format(chunks.embedded)} of ${format(chunks.total)} chunks`;

/**
 * How much of the repository is searched by meaning, in words a person can use. Null when
 * every chunk is (or nothing is known, as for imports made before this was recorded).
 */
export function searchCoverage(job: Job | null | undefined): string | null {
  const total = job?.chunks_total;
  const wordsOnly = job?.chunks_keyword_only;
  if (typeof total !== "number" || typeof wordsOnly !== "number") return null;
  if (wordsOnly <= 0 || total <= 0) return null;
  const capped = Math.min(job?.chunks_capped ?? 0, wordsOnly);
  const skipped = wordsOnly - capped;
  const reasons = [
    skipped > 0 ? `${format(skipped)} in test or generated files` : null,
    capped > 0 ? `${format(capped)} past the size limit` : null,
  ].filter((part): part is string => part !== null);
  return (
    `Search by meaning covers ${format(total - wordsOnly)} of ${format(total)} chunks. ` +
    `${format(wordsOnly)} are searched by words only: ${reasons.join(" and ")}.`
  );
}

/**
 * What a repository is doing, from its row. A job is FAILED only when its stage is "failed";
 * a quota pause keeps the stage at "embedding" with an error code, and is not a failure.
 * The repository is browsable (`ready`) before embedding finishes.
 */
export function repoState(repo: RepoListItem): RepoState {
  const job = repo.job;
  if (job?.too_large) {
    return {
      kind: "too_large",
      message: job.error ?? "This repository is too large to index.",
    };
  }
  if (job?.stage === "failed" || (!job && repo.status === "failed")) {
    // The code can still be browsed when only the search index failed (status stays ready).
    return {
      kind: "failed",
      message: job?.error ?? "Indexing failed. Remove it and add it again.",
      browsable: repo.status === "ready",
    };
  }
  const browsable = repo.status === "ready";
  if (job && job.stage !== "done") {
    if (job.stage === "embedding" && job.error_code === WAITING_FOR_QUOTA) {
      return {
        kind: "waiting_for_quota",
        progress: clamp(job.progress),
        browsable,
        chunks: chunkProgress(job),
        message: job.error ?? null,
      };
    }
    return {
      kind: "working",
      stage: job.stage,
      progress: clamp(job.progress),
      browsable,
      chunks: job.stage === "embedding" ? chunkProgress(job) : null,
    };
  }
  if (!job && repo.status !== "ready") {
    return {
      kind: "working",
      stage: "queued",
      progress: 0,
      browsable: false,
      chunks: null,
    };
  }
  return { kind: "ready" };
}

/** Nothing more will change without a new import. */
export const isSettled = (repo: RepoListItem): boolean => {
  const kind = repoState(repo).kind;
  return kind === "ready" || kind === "failed" || kind === "too_large";
};

/** A line under the repository name saying what is happening, when the summary is not ready. */
export function stateMessage(state: RepoState): string | null {
  switch (state.kind) {
    case "too_large":
    case "failed":
      return state.message;
    case "waiting_for_quota":
      return "Embedding resumes automatically. Browsing works meanwhile.";
    case "working":
      if (state.browsable) return "Browsing works while embedding finishes.";
      return state.stage === "queued"
        ? "Waiting to start."
        : `${stageLabel(state.stage)} the repository.`;
    default:
      return null;
  }
}

const FIRST_DELAY_MS = 3000;
const MAX_DELAY_MS = 30000;
const QUOTA_MIN_DELAY_MS = 15000;

/** Poll delay that grows 1.5x per unchanged poll, up to 30 s; quota waits poll slowly. */
export function pollDelay(
  unchangedPolls: number,
  waitingForQuota: boolean,
): number {
  const grown = Math.min(MAX_DELAY_MS, FIRST_DELAY_MS * 1.5 ** unchangedPolls);
  return Math.round(
    waitingForQuota ? Math.max(grown, QUOTA_MIN_DELAY_MS) : grown,
  );
}

/** Changes whenever something a person would notice changes. */
export function progressSignature(repos: readonly RepoListItem[]): string {
  return repos
    .map(
      (r) =>
        `${r.id}:${r.status}:${r.job?.stage}:${r.job?.progress}:${r.job?.error_code}:${r.job?.chunks_embedded}`,
    )
    .join("|");
}

const LANGUAGE_NAMES: Record<string, string> = {
  javascript: "JavaScript",
  typescript: "TypeScript",
  python: "Python",
  go: "Go",
  rust: "Rust",
  java: "Java",
  kotlin: "Kotlin",
  c: "C",
  cpp: "C++",
  csharp: "C#",
  ruby: "Ruby",
  php: "PHP",
  swift: "Swift",
  shell: "Shell",
  html: "HTML",
  css: "CSS",
};

/** "typescript" becomes "TypeScript"; unknown names are capitalized. */
export function languageName(id: string): string {
  return LANGUAGE_NAMES[id] ?? id.charAt(0).toUpperCase() + id.slice(1);
}

export type Backoff = {
  updates: number;
  signature: string;
  unchanged: number;
  delay: number;
};
export const NO_BACKOFF: Backoff = {
  updates: -1,
  signature: "",
  unchanged: 0,
  delay: 0,
};

/**
 * Advances the poll backoff once per new result. Interval functions are called on every
 * render, so a call with the same `updates` count returns the delay already chosen.
 */
export function backoffStep(
  previous: Backoff,
  updates: number,
  signature: string,
  waitingForQuota: boolean,
): Backoff {
  if (previous.updates === updates && previous.delay > 0) return previous;
  const unchanged =
    signature === previous.signature ? previous.unchanged + 1 : 0;
  return {
    updates,
    signature,
    unchanged,
    delay: pollDelay(unchanged, waitingForQuota),
  };
}
