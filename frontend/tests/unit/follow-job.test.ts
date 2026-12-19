import { describe, expect, it, vi } from "vitest";
import { ApiError } from "@/lib/api/error";
import {
  followJob,
  MAX_FAILURES,
  parseProgressEvent,
  reconnectDelay,
  type ProgressEvent,
} from "@/lib/repos/follow-job";
import type { SseEvent } from "@/lib/sse/parser";

const progress = (
  stage: string,
  value: number,
  extra: object = {},
): SseEvent => ({
  event: "progress",
  data: JSON.stringify({
    stage,
    progress: value,
    error_code: null,
    error: null,
    ...extra,
  }),
});

async function* events(...items: SseEvent[]) {
  for (const item of items) yield item;
}

/** A stream that yields some events, then fails or ends. */
async function* brokenAfter(items: SseEvent[], error?: Error) {
  for (const item of items) yield item;
  if (error) throw error;
}

const apiError = (status: number, retryAfterSeconds?: number) =>
  new ApiError({ status, code: "x", message: "x", retryAfterSeconds });

function run(open: (...args: never[]) => unknown) {
  const controller = new AbortController();
  const received: ProgressEvent[] = [];
  const onGiveUp = vi.fn();
  const sleeps: number[] = [];
  const done = followJob({
    jobId: 7,
    signal: controller.signal,
    onEvent: (event) => received.push(event),
    onGiveUp,
    open: open as never,
    sleep: async (ms) => {
      sleeps.push(ms);
    },
  });
  return { controller, received, onGiveUp, sleeps, done };
}

describe("parseProgressEvent", () => {
  it("reads a valid event", () => {
    expect(
      parseProgressEvent(
        '{"stage":"parsing","progress":40,"error_code":null,"error":null}',
      ),
    ).toEqual({
      stage: "parsing",
      progress: 40,
      error_code: null,
      error: null,
      chunks_embedded: null,
      chunks_to_embed: null,
    });
  });

  it.each([
    "not json",
    "null",
    "[]",
    '{"stage":"exploding","progress":1}',
    '{"stage":"parsing","progress":"1"}',
    '{"stage":"parsing"}',
  ])("rejects %s", (data) => {
    expect(parseProgressEvent(data)).toBeNull();
  });
});

describe("reconnectDelay", () => {
  it("doubles from one second up to fifteen", () => {
    expect([1, 2, 3, 4, 5, 6].map((n) => reconnectDelay(n))).toEqual([
      1000, 2000, 4000, 8000, 15000, 15000,
    ]);
  });

  it("waits at least as long as the server asked", () => {
    expect(reconnectDelay(1, 30)).toBe(30000);
    expect(reconnectDelay(4, 2)).toBe(8000);
  });
});

describe("followJob", () => {
  it("reports each event and stops at done, opening the job's stream once", async () => {
    const open = vi
      .fn()
      .mockResolvedValue(
        events(progress("parsing", 10), progress("done", 100)),
      );
    const { received, onGiveUp, done } = run(open);
    await done;
    expect(received.map((e) => e.stage)).toEqual(["parsing", "done"]);
    expect(open).toHaveBeenCalledTimes(1);
    expect(open.mock.calls[0][0]).toBe("/api/v1/jobs/7/events");
    expect(onGiveUp).not.toHaveBeenCalled();
  });

  it("stops at failed", async () => {
    const open = vi
      .fn()
      .mockResolvedValue(events(progress("failed", 30, { error: "boom" })));
    const { received, done } = run(open);
    await done;
    expect(received[0]).toMatchObject({ stage: "failed", error: "boom" });
    expect(open).toHaveBeenCalledTimes(1);
  });

  it("ignores heartbeats-as-events, other event names and malformed data", async () => {
    const open = vi
      .fn()
      .mockResolvedValue(
        events(
          { event: "message", data: "x" },
          { event: "progress", data: "{bad" },
          progress("embedding", 50),
          progress("done", 100),
        ),
      );
    const { received, done } = run(open);
    await done;
    expect(received.map((e) => e.stage)).toEqual(["embedding", "done"]);
  });

  it("reconnects after a dropped stream and carries on", async () => {
    const open = vi
      .fn()
      .mockResolvedValueOnce(
        brokenAfter([progress("parsing", 10)], new Error("reset")),
      )
      .mockResolvedValueOnce(
        events(progress("parsing", 30), progress("done", 100)),
      );
    const { received, sleeps, onGiveUp, done } = run(open);
    await done;
    expect(received.map((e) => e.progress)).toEqual([10, 30, 100]);
    expect(open).toHaveBeenCalledTimes(2);
    expect(sleeps).toEqual([1000]);
    expect(onGiveUp).not.toHaveBeenCalled();
  });

  it("reconnects when the server closes the stream without a final event", async () => {
    const open = vi
      .fn()
      .mockResolvedValueOnce(events(progress("embedding", 20)))
      .mockResolvedValueOnce(events(progress("done", 100)));
    const { received, done } = run(open);
    await done;
    expect(received.map((e) => e.stage)).toEqual(["embedding", "done"]);
  });

  it("backs off between failed attempts, then gives up so the caller can poll", async () => {
    const open = vi.fn().mockRejectedValue(apiError(0));
    const { sleeps, onGiveUp, done } = run(open);
    await done;
    expect(open).toHaveBeenCalledTimes(MAX_FAILURES);
    expect(sleeps).toEqual([1000, 2000, 4000]);
    expect(onGiveUp).toHaveBeenCalledExactlyOnceWith("too_many_failures");
  });

  it("starts counting failures again after an event arrives", async () => {
    const open = vi
      .fn()
      .mockRejectedValueOnce(apiError(0))
      .mockRejectedValueOnce(apiError(0))
      .mockResolvedValueOnce(
        brokenAfter([progress("parsing", 5)], new Error("reset")),
      )
      .mockRejectedValueOnce(apiError(0))
      .mockResolvedValueOnce(events(progress("done", 100)));
    const { received, onGiveUp, done } = run(open);
    await done;
    expect(received.at(-1)?.stage).toBe("done");
    expect(onGiveUp).not.toHaveBeenCalled();
  });

  it("waits for Retry-After on a 429 rather than hammering the server", async () => {
    const open = vi
      .fn()
      .mockRejectedValueOnce(apiError(429, 20))
      .mockResolvedValueOnce(events(progress("done", 100)));
    const { sleeps, done } = run(open);
    await done;
    expect(sleeps).toEqual([20000]);
  });

  it.each([401, 403, 404, 422])(
    "gives up at once on a %i, which retrying cannot fix",
    async (status) => {
      const open = vi.fn().mockRejectedValue(apiError(status));
      const { onGiveUp, sleeps, done } = run(open);
      await done;
      expect(open).toHaveBeenCalledTimes(1);
      expect(sleeps).toEqual([]);
      expect(onGiveUp).toHaveBeenCalledExactlyOnceWith("unavailable");
    },
  );

  it("retries a 5xx", async () => {
    const open = vi
      .fn()
      .mockRejectedValueOnce(apiError(503))
      .mockResolvedValueOnce(events(progress("done", 100)));
    const { onGiveUp, done } = run(open);
    await done;
    expect(open).toHaveBeenCalledTimes(2);
    expect(onGiveUp).not.toHaveBeenCalled();
  });

  it("stops when aborted, without reporting a failure", async () => {
    const controller = new AbortController();
    const open = vi.fn().mockImplementation(() => {
      controller.abort();
      return Promise.reject(new DOMException("aborted", "AbortError"));
    });
    const onGiveUp = vi.fn();
    await followJob({
      jobId: 1,
      signal: controller.signal,
      onEvent: vi.fn(),
      onGiveUp,
      open: open as never,
      sleep: async () => undefined,
    });
    expect(onGiveUp).not.toHaveBeenCalled();
    expect(open).toHaveBeenCalledTimes(1);
  });
});
