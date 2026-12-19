import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ChatEvent } from "@/lib/chat/events";
import { runChat, type RunChatOptions } from "@/lib/chat/run-chat";
import { useChatStream } from "@/lib/chat/use-chat-stream";
import { chatErrorFromCode } from "@/lib/chat/errors";

vi.mock("@/lib/chat/run-chat", () => ({ runChat: vi.fn() }));
const run = vi.mocked(runChat);

let client: QueryClient;
function wrapper({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

/** A chat run that finishes when the test says so, like a real stream. */
function controlledRun() {
  let options!: RunChatOptions;
  let finish!: () => void;
  run.mockImplementationOnce((o) => {
    options = o;
    return new Promise<void>((resolve) => {
      finish = resolve;
    });
  });
  return {
    get options() {
      return options;
    },
    emit: (event: ChatEvent) => act(() => options.onEvent(event)),
    fail: (code: string) => act(() => options.onFail(chatErrorFromCode(code))),
    end: () => act(async () => finish()),
  };
}

const done: ChatEvent = {
  type: "done",
  sessionId: 4,
  messageId: 8,
  content: "Saved answer.",
  model: "m",
};

beforeEach(() => {
  client = new QueryClient();
  run.mockReset();
});

describe("useChatStream", () => {
  it("starts idle", () => {
    const { result } = renderHook(() => useChatStream({ repoId: 3 }), {
      wrapper,
    });
    expect(result.current.turn.status).toBe("idle");
    expect(result.current.busy).toBe(false);
  });

  it("sends the question, streams tokens, and ends with the saved text", async () => {
    const stream = controlledRun();
    const onAnswered = vi.fn();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const { result } = renderHook(
      () => useChatStream({ repoId: 3, onAnswered }),
      { wrapper },
    );

    let accepted = false;
    act(() => {
      accepted = result.current.send("  How does it work?  ");
    });
    expect(accepted).toBe(true);
    expect(result.current.turn).toMatchObject({
      status: "sending",
      question: "How does it work?",
    });
    expect(stream.options).toMatchObject({
      repoId: 3,
      sessionId: null,
      message: "How does it work?",
    });

    await stream.emit({ type: "token", text: "Draft [a.py:L1-L99]" });
    expect(result.current.turn).toMatchObject({
      status: "streaming",
      text: "Draft [a.py:L1-L99]",
    });
    expect(result.current.busy).toBe(true);

    await stream.emit(done);
    expect(result.current.turn).toMatchObject({
      status: "done",
      text: "Saved answer.",
      sessionId: 4,
      messageId: 8,
    });
    expect(onAnswered).toHaveBeenCalledExactlyOnceWith(4);
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["repos", 3, "chat"] });
    await stream.end();
    expect(result.current.busy).toBe(false);
  });

  it("ignores empty questions", () => {
    const { result } = renderHook(() => useChatStream({ repoId: 3 }), {
      wrapper,
    });
    let accepted = true;
    act(() => {
      accepted = result.current.send("   ");
    });
    expect(accepted).toBe(false);
    expect(run).not.toHaveBeenCalled();
  });

  it("refuses a second question while one is out", async () => {
    const stream = controlledRun();
    const { result } = renderHook(() => useChatStream({ repoId: 3 }), {
      wrapper,
    });
    act(() => void result.current.send("first"));
    let second = true;
    act(() => {
      second = result.current.send("second");
    });
    expect(second).toBe(false);
    expect(run).toHaveBeenCalledTimes(1);
    await stream.emit(done);
    await stream.end();
  });

  it("stop cancels the request and keeps the partial answer", async () => {
    const stream = controlledRun();
    const { result } = renderHook(() => useChatStream({ repoId: 3 }), {
      wrapper,
    });
    act(() => void result.current.send("question"));
    await stream.emit({ type: "token", text: "partial" });

    act(() => result.current.stop());
    expect(stream.options.signal.aborted).toBe(true);
    expect(result.current.turn).toMatchObject({
      status: "stopped",
      text: "partial",
    });

    // A late event from the closed stream changes nothing.
    await stream.emit({ type: "token", text: " late" });
    expect(result.current.turn.text).toBe("partial");
    await stream.end();
    expect(result.current.busy).toBe(false);
  });

  it("lets a new question be asked after stop", async () => {
    const first = controlledRun();
    const { result } = renderHook(() => useChatStream({ repoId: 3 }), {
      wrapper,
    });
    act(() => void result.current.send("one"));
    act(() => result.current.stop());
    await first.end();

    const second = controlledRun();
    let accepted = false;
    act(() => {
      accepted = result.current.send("two");
    });
    expect(accepted).toBe(true);
    expect(result.current.turn).toMatchObject({
      status: "sending",
      question: "two",
      text: "",
    });
    await second.end();
  });

  it("shows an error from the stream, never retries, and allows asking again by hand", async () => {
    const stream = controlledRun();
    const { result } = renderHook(() => useChatStream({ repoId: 3 }), {
      wrapper,
    });
    act(() => void result.current.send("question"));
    await stream.emit({
      type: "error",
      code: "llm_rate_limited",
      message: "x",
    });
    expect(result.current.turn.status).toBe("error");
    expect(result.current.turn.error).toMatchObject({ kind: "busy" });
    await stream.end();

    await new Promise((r) => setTimeout(r, 50));
    expect(run).toHaveBeenCalledTimes(1); // Nothing started on its own.

    const again = controlledRun();
    act(() => void result.current.send("question"));
    expect(run).toHaveBeenCalledTimes(2);
    await again.end();
  });

  it("shows a failure before the stream opened", async () => {
    const stream = controlledRun();
    const { result } = renderHook(() => useChatStream({ repoId: 3 }), {
      wrapper,
    });
    act(() => void result.current.send("question"));
    await stream.fail("repo_not_ready");
    expect(result.current.turn.error).toMatchObject({ kind: "not_ready" });
    await stream.end();
    expect(run).toHaveBeenCalledTimes(1);
  });

  it("continues the conversation that the first answer created", async () => {
    const first = controlledRun();
    const { result } = renderHook(() => useChatStream({ repoId: 3 }), {
      wrapper,
    });
    act(() => void result.current.send("one"));
    await first.emit(done);
    await first.end();

    const second = controlledRun();
    act(() => void result.current.send("two"));
    expect(second.options.sessionId).toBe(4);
    await second.end();
  });

  it("starts from the conversation it is given, and reset can switch it", async () => {
    const { result } = renderHook(
      () => useChatStream({ repoId: 3, sessionId: 12 }),
      { wrapper },
    );
    const stream = controlledRun();
    act(() => void result.current.send("hi"));
    expect(stream.options.sessionId).toBe(12);
    act(() => result.current.reset(null));
    expect(result.current.turn).toMatchObject({
      status: "idle",
      sessionId: null,
      text: "",
    });
    expect(stream.options.signal.aborted).toBe(true);
    await stream.end();
  });

  it("cancels the request when the page is left", async () => {
    const stream = controlledRun();
    const { result, unmount } = renderHook(() => useChatStream({ repoId: 3 }), {
      wrapper,
    });
    act(() => void result.current.send("question"));
    await waitFor(() => expect(stream.options.signal.aborted).toBe(false));
    unmount();
    expect(stream.options.signal.aborted).toBe(true);
  });
});
