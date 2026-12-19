import { describe, expect, it } from "vitest";
import { chatErrorFromApi, chatErrorFromCode } from "@/lib/chat/errors";
import { parseChatEvent } from "@/lib/chat/events";
import { ApiError } from "@/lib/api/error";

const event = (name: string, data: unknown) => ({
  event: name,
  data: typeof data === "string" ? data : JSON.stringify(data),
});

describe("parseChatEvent", () => {
  it("reads each of the four events", () => {
    expect(parseChatEvent(event("token", { text: "Hel" }))).toEqual({
      type: "token",
      text: "Hel",
    });
    expect(
      parseChatEvent(
        event("citations", {
          citations: [{ path: "a.py", start_line: 1, end_line: 2 }],
        }),
      ),
    ).toEqual({
      type: "citations",
      citations: [{ path: "a.py", start_line: 1, end_line: 2 }],
    });
    expect(
      parseChatEvent(
        event("done", {
          session_id: 4,
          message_id: 9,
          content: "Final [a.py:L1-L2]",
          model: "m",
          tokens_in: 1,
          tokens_out: 2,
        }),
      ),
    ).toEqual({
      type: "done",
      sessionId: 4,
      messageId: 9,
      content: "Final [a.py:L1-L2]",
      model: "m",
    });
    expect(
      parseChatEvent(
        event("error", { code: "llm_unavailable", message: "down" }),
      ),
    ).toEqual({
      type: "error",
      code: "llm_unavailable",
      message: "down",
    });
  });

  it("keeps an empty token and a token with newlines exactly", () => {
    expect(parseChatEvent(event("token", { text: "" }))).toEqual({
      type: "token",
      text: "",
    });
    expect(parseChatEvent(event("token", { text: "a\n\nb" }))).toEqual({
      type: "token",
      text: "a\n\nb",
    });
  });

  it.each([
    ["not json", event("token", "{oops")],
    ["json that is not an object", event("token", "[1]")],
    ["a token without text", event("token", { text: 5 })],
    ["citations that are not a list", event("citations", { citations: "x" })],
    [
      "a citation without lines",
      event("citations", { citations: [{ path: "a" }] }),
    ],
    ["done without content", event("done", { session_id: 1, message_id: 2 })],
    [
      "done with a bad id",
      event("done", { session_id: "1", message_id: 2, content: "x" }),
    ],
    ["error without a code", event("error", { message: "x" })],
    ["an unknown event", event("mystery", { a: 1 })],
  ])("returns null for %s", (_name, raw) => {
    expect(parseChatEvent(raw)).toBeNull();
  });
});

describe("chat errors", () => {
  it("explains known codes in plain words", () => {
    expect(chatErrorFromCode("llm_rate_limited")).toMatchObject({
      kind: "busy",
    });
    expect(chatErrorFromCode("llm_unavailable")).toMatchObject({
      kind: "unavailable",
    });
    expect(chatErrorFromCode("repo_not_ready")).toMatchObject({
      kind: "not_ready",
    });
    expect(chatErrorFromCode("something_new")).toMatchObject({
      kind: "unknown",
      code: "something_new",
    });
  });

  it("never shows the server's wording, only ours", () => {
    expect(chatErrorFromCode("internal_error").message).not.toContain(
      "Traceback",
    );
  });

  it("maps refusals before the stream opened", () => {
    const api = (status: number, retryAfterSeconds?: number, code = "x") =>
      chatErrorFromApi(
        new ApiError({ status, code, message: "m", retryAfterSeconds }),
      );
    expect(api(409)).toMatchObject({ kind: "not_ready" });
    expect(api(404)).toMatchObject({ kind: "not_found" });
    expect(api(422)).toMatchObject({ kind: "invalid" });
    expect(api(0)).toMatchObject({ kind: "network" });
    expect(api(429, 30)).toMatchObject({
      kind: "rate_limited",
      retryAfterSeconds: 30,
      message: "You are asking too quickly. Try again in 30 seconds.",
    });
    expect(api(429)).toMatchObject({
      kind: "rate_limited",
      message: "You are asking too quickly. Try again shortly.",
    });
    expect(api(503, undefined, "llm_unavailable")).toMatchObject({
      kind: "unavailable",
    });
  });
});
