import { describe, expect, it, vi } from "vitest";
import { ApiError } from "@/lib/api/error";
import type { ChatEvent } from "@/lib/chat/events";
import { runChat } from "@/lib/chat/run-chat";
import type { ChatError } from "@/lib/chat/errors";
import type { SseEvent } from "@/lib/sse/parser";

const sse = (event: string, data: unknown): SseEvent => ({
  event,
  data: JSON.stringify(data),
});
const token = (text: string) => sse("token", { text });
const doneEvent = sse("done", {
  session_id: 4,
  message_id: 9,
  content: "Final.",
  model: "m",
  tokens_in: 1,
  tokens_out: 1,
});

async function* stream(items: SseEvent[], error?: Error) {
  for (const item of items) yield item;
  if (error) throw error;
}

function setup(
  open: (...args: never[]) => unknown,
  overrides: { sessionId?: number | null; signal?: AbortSignal } = {},
) {
  const events: ChatEvent[] = [];
  const fails: ChatError[] = [];
  const signal = overrides.signal ?? new AbortController().signal;
  const done = runChat({
    repoId: 3,
    sessionId: overrides.sessionId ?? null,
    message: "How does it work?",
    signal,
    onEvent: (e) => events.push(e),
    onFail: (e) => fails.push(e),
    open: open as never,
  });
  return { events, fails, done };
}

describe("runChat", () => {
  it("posts the question to the repository's chat and reports each event until done", async () => {
    const open = vi
      .fn()
      .mockResolvedValue(
        stream([
          token("Hel"),
          token("lo"),
          sse("citations", { citations: [] }),
          doneEvent,
        ]),
      );
    const { events, fails, done } = setup(open);
    await done;
    expect(events.map((e) => e.type)).toEqual([
      "token",
      "token",
      "citations",
      "done",
    ]);
    expect(fails).toEqual([]);
    expect(open).toHaveBeenCalledTimes(1);
    expect(open.mock.calls[0][0]).toBe("/api/v1/repos/3/chat");
    expect(open.mock.calls[0][2]).toEqual({
      method: "POST",
      json: { message: "How does it work?" },
    });
  });

  it("continues a conversation by sending its id", async () => {
    const open = vi.fn().mockResolvedValue(stream([doneEvent]));
    await setup(open, { sessionId: 12 }).done;
    expect(open.mock.calls[0][2]).toEqual({
      method: "POST",
      json: { session_id: 12, message: "How does it work?" },
    });
  });

  it("stops reading at an error event and reports it as an event", async () => {
    const open = vi
      .fn()
      .mockResolvedValue(
        stream([
          token("part"),
          sse("error", { code: "llm_unavailable", message: "x" }),
          token("never"),
        ]),
      );
    const { events, fails, done } = setup(open);
    await done;
    expect(events.map((e) => e.type)).toEqual(["token", "error"]);
    expect(fails).toEqual([]);
  });

  it("ignores heartbeats-as-events and unreadable events", async () => {
    const open = vi
      .fn()
      .mockResolvedValue(
        stream([
          { event: "token", data: "{bad" },
          { event: "mystery", data: "{}" },
          token("ok"),
          doneEvent,
        ]),
      );
    const { events, done } = setup(open);
    await done;
    expect(events.map((e) => e.type)).toEqual(["token", "done"]);
  });

  it("reports a stream that ends without done or error as interrupted, and does NOT retry", async () => {
    const open = vi.fn().mockResolvedValue(stream([token("cut off")]));
    const { events, fails, done } = setup(open);
    await done;
    expect(events).toHaveLength(1);
    expect(fails).toHaveLength(1);
    expect(fails[0]).toMatchObject({ kind: "interrupted" });
    expect(open).toHaveBeenCalledTimes(1);
  });

  it("reports a connection that breaks mid-answer, and does not retry", async () => {
    const open = vi
      .fn()
      .mockResolvedValue(stream([token("a")], new Error("reset")));
    const { fails, done } = setup(open);
    await done;
    expect(fails[0]).toMatchObject({ kind: "interrupted" });
    expect(open).toHaveBeenCalledTimes(1);
  });

  it.each([
    [409, "not_ready"],
    [404, "not_found"],
    [422, "invalid"],
    [429, "rate_limited"],
    [0, "network"],
  ])(
    "maps a refused request (%i) to %s, without retrying",
    async (status, kind) => {
      const open = vi.fn().mockRejectedValue(
        new ApiError({
          status,
          code: "x",
          message: "m",
          retryAfterSeconds: status === 429 ? 20 : undefined,
        }),
      );
      const { fails, done } = setup(open);
      await done;
      expect(fails).toHaveLength(1);
      expect(fails[0].kind).toBe(kind);
      expect(open).toHaveBeenCalledTimes(1);
    },
  );

  it("says nothing when aborted, before or during the stream", async () => {
    const controller = new AbortController();
    const open = vi.fn().mockImplementation(() => {
      controller.abort();
      return Promise.reject(new DOMException("aborted", "AbortError"));
    });
    const { events, fails, done } = setup(open, { signal: controller.signal });
    await done;
    expect(events).toEqual([]);
    expect(fails).toEqual([]);

    const during = new AbortController();
    const mid = vi.fn().mockResolvedValue(
      (async function* () {
        yield token("a");
        during.abort();
      })(),
    );
    const second = setup(mid, { signal: during.signal });
    await second.done;
    expect(second.fails).toEqual([]);
  });
});
