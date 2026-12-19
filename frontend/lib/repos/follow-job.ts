import { ApiError } from "@/lib/api/error";
import type { JobStage } from "@/lib/api/types";
import { openEventStream } from "@/lib/sse/stream";

export type ProgressEvent = {
  stage: JobStage;
  progress: number;
  error_code: string | null;
  error: string | null;
  /** Chunks embedded so far and chunks that will be, once embedding has started. */
  chunks_embedded: number | null;
  chunks_to_embed: number | null;
};

const count = (value: unknown): number | null =>
  typeof value === "number" && Number.isInteger(value) && value >= 0
    ? value
    : null;

const STAGES: readonly string[] = [
  "queued",
  "downloading",
  "parsing",
  "embedding",
  "summarizing",
  "done",
  "failed",
];

/** Reads the data of a `progress` event, or null if it is not shaped as expected. */
export function parseProgressEvent(data: string): ProgressEvent | null {
  let value: unknown;
  try {
    value = JSON.parse(data);
  } catch {
    return null;
  }
  if (typeof value !== "object" || value === null) return null;
  const {
    stage,
    progress,
    error_code,
    error,
    chunks_embedded,
    chunks_to_embed,
  } = value as Record<string, unknown>;
  if (typeof stage !== "string" || !STAGES.includes(stage)) return null;
  if (typeof progress !== "number" || !Number.isFinite(progress)) return null;
  return {
    stage: stage as JobStage,
    progress,
    error_code: typeof error_code === "string" ? error_code : null,
    error: typeof error === "string" ? error : null,
    chunks_embedded: count(chunks_embedded),
    chunks_to_embed: count(chunks_to_embed),
  };
}

export const isFinalStage = (stage: JobStage): boolean =>
  stage === "done" || stage === "failed";

const BASE_DELAY_MS = 1000;
const MAX_DELAY_MS = 15000;
/** Failed connection attempts in a row, with no event in between, before polling takes over. */
export const MAX_FAILURES = 4;

/** 1 s, 2 s, 4 s, 8 s, then 15 s. A server's Retry-After wins when it is longer. */
export function reconnectDelay(
  failures: number,
  retryAfterSeconds?: number,
): number {
  const backoff = Math.min(
    MAX_DELAY_MS,
    BASE_DELAY_MS * 2 ** Math.max(0, failures - 1),
  );
  return Math.max(backoff, (retryAfterSeconds ?? 0) * 1000);
}

/** An error that asking again will not fix: not signed in, not allowed, or no such job. */
function isPermanent(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    error.status >= 400 &&
    error.status < 500 &&
    error.status !== 429 &&
    error.status !== 408
  );
}

export type FollowOptions = {
  jobId: number;
  signal: AbortSignal;
  onEvent: (event: ProgressEvent) => void;
  /** The stream cannot be kept up. Poll instead. Called at most once. */
  onGiveUp: (reason: "unavailable" | "too_many_failures") => void;
  /** Called when a connection opens, so the UI can say it is live. */
  onConnected?: () => void;
  open?: typeof openEventStream;
  sleep?: (ms: number, signal: AbortSignal) => Promise<void>;
};

export function abortableSleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) return resolve();
    const timer = setTimeout(resolve, ms);
    signal.addEventListener(
      "abort",
      () => {
        clearTimeout(timer);
        resolve();
      },
      { once: true },
    );
  });
}

/**
 * Follows one import job over its event stream until it finishes. If the connection drops it
 * reconnects with backoff (progress streams only, never chat). After repeated failures with
 * no events, or on an error that retrying cannot fix, it gives up so the caller can poll.
 * The server sends the current state first on every connection, so a reconnect catches up.
 */
export async function followJob({
  jobId,
  signal,
  onEvent,
  onGiveUp,
  onConnected,
  open = openEventStream,
  sleep = abortableSleep,
}: FollowOptions): Promise<void> {
  let failures = 0;
  while (!signal.aborted) {
    let retryAfter: number | undefined;
    let sawEvent = false;
    try {
      const events = await open(`/api/v1/jobs/${jobId}/events`, signal);
      onConnected?.();
      for await (const raw of events) {
        if (raw.event !== "progress") continue;
        const event = parseProgressEvent(raw.data);
        if (!event) continue;
        sawEvent = true;
        failures = 0;
        onEvent(event);
        if (isFinalStage(event.stage)) return;
      }
      // The server closed the stream without a final event (its time limit, a proxy). Reconnect.
    } catch (error) {
      if (signal.aborted) return;
      if (isPermanent(error)) {
        onGiveUp("unavailable");
        return;
      }
      if (error instanceof ApiError) retryAfter = error.retryAfterSeconds;
    }
    if (signal.aborted) return;
    if (!sawEvent) failures += 1;
    if (failures >= MAX_FAILURES) {
      onGiveUp("too_many_failures");
      return;
    }
    await sleep(reconnectDelay(Math.max(1, failures), retryAfter), signal);
  }
}
