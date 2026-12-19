import { describe, expect, it } from "vitest";
import { chatErrorFromCode } from "@/lib/chat/errors";
import {
  chatReducer,
  initialTurn,
  isBusy,
  type ChatAction,
  type ChatTurn,
} from "@/lib/chat/state";

const run = (actions: ChatAction[], from: ChatTurn = initialTurn) =>
  actions.reduce(chatReducer, from);
const send: ChatAction = { type: "send", question: "How?", sessionId: null };
const token = (text: string): ChatAction => ({
  type: "event",
  event: { type: "token", text },
});
const done = (content: string): ChatAction => ({
  type: "event",
  event: { type: "done", sessionId: 7, messageId: 11, content, model: "m" },
});

describe("chatReducer", () => {
  it("starts a turn as sending, keeping the question and the conversation", () => {
    const turn = run([{ type: "send", question: "How?", sessionId: 5 }]);
    expect(turn).toMatchObject({
      status: "sending",
      question: "How?",
      sessionId: 5,
      text: "",
      error: null,
    });
    expect(isBusy(turn)).toBe(true);
  });

  it("appends tokens in order and becomes streaming", () => {
    const turn = run([send, token("He"), token("llo"), token(", ")]);
    expect(turn).toMatchObject({ status: "streaming", text: "Hello, " });
  });

  it("holds the citations that arrive after the text", () => {
    const turn = run([
      send,
      token("x"),
      {
        type: "event",
        event: {
          type: "citations",
          citations: [{ path: "a.py", start_line: 1, end_line: 2 }],
        },
      },
    ]);
    expect(turn.citations).toEqual([
      { path: "a.py", start_line: 1, end_line: 2 },
    ]);
    expect(turn.status).toBe("streaming");
  });

  it("REPLACES the streamed text with the saved content on done", () => {
    const turn = run([
      send,
      token("See [a.py:L1-L99] and [b.py:L5]."),
      done("See [b.py:L5-L5]."),
    ]);
    expect(turn.status).toBe("done");
    expect(turn.text).toBe("See [b.py:L5-L5].");
    expect(turn.sessionId).toBe(7);
    expect(turn.messageId).toBe(11);
    expect(isBusy(turn)).toBe(false);
  });

  it("uses the saved content even when no token arrived", () => {
    expect(run([send, done("Whole answer.")]).text).toBe("Whole answer.");
  });

  it("turns a stream error into an error state, keeping the partial text", () => {
    const turn = run([
      send,
      token("partial"),
      {
        type: "event",
        event: { type: "error", code: "llm_rate_limited", message: "x" },
      },
    ]);
    expect(turn).toMatchObject({ status: "error", text: "partial" });
    expect(turn.error).toMatchObject({ kind: "busy" });
  });

  it("turns a failure before or during the stream into an error", () => {
    const error = chatErrorFromCode("repo_not_ready");
    expect(run([send, { type: "fail", error }])).toMatchObject({
      status: "error",
      error,
    });
  });

  it("stop keeps the partial text and ends the turn", () => {
    const turn = run([send, token("par"), { type: "stop" }]);
    expect(turn).toMatchObject({ status: "stopped", text: "par" });
    expect(isBusy(turn)).toBe(false);
  });

  it("ignores events that arrive after stop, failure or completion", () => {
    const stopped = run([send, token("a"), { type: "stop" }]);
    expect(chatReducer(stopped, token("late"))).toBe(stopped);
    expect(chatReducer(stopped, done("late"))).toBe(stopped);

    const failed = run([
      send,
      { type: "fail", error: chatErrorFromCode("llm_unavailable") },
    ]);
    expect(chatReducer(failed, token("late"))).toBe(failed);

    const finished = run([send, done("final")]);
    expect(chatReducer(finished, token("late"))).toBe(finished);
    expect(chatReducer(finished, { type: "stop" })).toBe(finished);
  });

  it("a new send clears the previous answer, error and citations", () => {
    const failed = run([
      send,
      token("old"),
      { type: "fail", error: chatErrorFromCode("llm_unavailable") },
    ]);
    const next = chatReducer(failed, {
      type: "send",
      question: "Again?",
      sessionId: 3,
    });
    expect(next).toMatchObject({
      status: "sending",
      question: "Again?",
      text: "",
      error: null,
      citations: [],
      sessionId: 3,
    });
  });

  it("reset returns to idle, optionally in another conversation", () => {
    const turn = run([send, token("x")]);
    expect(chatReducer(turn, { type: "reset" })).toEqual(initialTurn);
    expect(chatReducer(turn, { type: "reset", sessionId: 9 }).sessionId).toBe(
      9,
    );
  });
});
