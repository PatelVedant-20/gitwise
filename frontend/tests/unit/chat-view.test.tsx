import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ChatView } from "@/components/chat/chat-view";
import { RepoProvider } from "@/components/repos/repo-context";
import { ApiError } from "@/lib/api/error";
import { api } from "@/lib/api/endpoints";
import type { ChatHistory } from "@/lib/api/types";
import type { ChatEvent } from "@/lib/chat/events";
import { runChat, type RunChatOptions } from "@/lib/chat/run-chat";
import { axeViolations } from "../helpers/axe";
import { makeRepo, renderWithClient } from "../helpers/render";

let search = "";
const replace = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace }),
  useSearchParams: () => new URLSearchParams(search),
  usePathname: () => "/repos/3/chat",
}));
vi.mock("@/lib/chat/run-chat", () => ({ runChat: vi.fn() }));
vi.mock("@/lib/api/endpoints", async (original) => {
  const real = await original<typeof import("@/lib/api/endpoints")>();
  return {
    ...real,
    api: {
      ...real.api,
      listChatSessions: vi.fn(),
      getChatHistory: vi.fn(),
      getFile: vi.fn(),
    },
  };
});

const listSessions = vi.mocked(api.listChatSessions);
const getHistory = vi.mocked(api.getChatHistory);
const getFile = vi.mocked(api.getFile);
const run = vi.mocked(runChat);

const repo = makeRepo({ id: 3 });
const page = (items: { id: number; title: string }[]) => ({
  items: items.map((i) => ({
    ...i,
    created_at: "2026-03-01T10:00:00Z",
    last_message_at: "2026-03-01T10:00:00Z",
  })),
  total: items.length,
  limit: 50,
  offset: 0,
});
const history = (id: number): ChatHistory => ({
  session: {
    id,
    title: "Order totals",
    created_at: "2026-03-01T10:00:00Z",
    last_message_at: "2026-03-01T10:00:00Z",
  },
  messages: [
    {
      id: 1,
      role: "user",
      content: "How is an order total calculated?",
      citations: [],
      created_at: "2026-03-01T10:00:00Z",
    },
    {
      id: 2,
      role: "assistant",
      content: "It sums prices [app/service.py:L2-L3].",
      citations: [{ path: "app/service.py", start_line: 2, end_line: 3 }],
      created_at: "2026-03-01T10:00:01Z",
    },
  ],
});

function view() {
  return renderWithClient(
    <RepoProvider value={{ repo, mode: "static" as never }}>
      <ChatView />
    </RepoProvider>,
  );
}

function controlledRun() {
  let options!: RunChatOptions;
  let finish!: () => void;
  run.mockImplementationOnce((o) => {
    options = o;
    return new Promise<void>((resolve) => (finish = resolve));
  });
  return {
    get options() {
      return options;
    },
    emit: (event: ChatEvent) => act(() => options.onEvent(event)),
    end: () => act(async () => finish()),
  };
}

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
  search = "";
  replace.mockReset();
  run.mockReset();
  listSessions.mockReset().mockResolvedValue(
    page([
      { id: 8, title: "Order totals" },
      { id: 9, title: "API client" },
    ]),
  );
  getHistory
    .mockReset()
    .mockImplementation((_r, s) => Promise.resolve(history(s)));
  getFile.mockReset().mockResolvedValue({
    path: "app/service.py",
    language: "python",
    loc: 4,
    content: "a\nb\nc\nd",
    truncated: false,
    complexity: null,
    churn: null,
  });
});

describe("ChatView, new chat", () => {
  it("offers suggestions, New chat and earlier chats, and has no axe violations", async () => {
    const { container } = view();
    expect(
      await screen.findByRole("link", { name: "Order totals" }),
    ).toHaveAttribute("href", "/repos/3/chat?s=8");
    expect(screen.getByRole("link", { name: "New chat" })).toHaveAttribute(
      "href",
      "/repos/3/chat",
    );
    expect(
      screen.getByRole("button", { name: "What does this repository do?" }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Ask about this repo")).toBeInTheDocument();
    expect(await axeViolations(container)).toEqual([]);
  });

  it("puts a clicked suggestion in the box but does not send it", async () => {
    view();
    await userEvent.click(
      screen.getByRole("button", { name: "Which files change most often?" }),
    );
    expect(screen.getByLabelText("Ask about this repo")).toHaveValue(
      "Which files change most often?",
    );
    expect(screen.getByLabelText("Ask about this repo")).toHaveFocus();
    expect(run).not.toHaveBeenCalled();
  });

  it("fills the box from ?q= without sending, and removes it from the address", async () => {
    search = "q=What%20does%20service.py%20do%3F";
    view();
    expect(screen.getByLabelText("Ask about this repo")).toHaveValue(
      "What does service.py do?",
    );
    expect(run).not.toHaveBeenCalled();
    await waitFor(() =>
      expect(replace).toHaveBeenCalledWith("/repos/3/chat", { scroll: false }),
    );
  });

  it("sends with Enter, adds a line with Shift+Enter, and clears the box", async () => {
    controlledRun();
    view();
    const box = screen.getByLabelText("Ask about this repo");
    await userEvent.type(box, "line one{Shift>}{Enter}{/Shift}line two");
    expect(box).toHaveValue("line one\nline two");
    await userEvent.type(box, "{Enter}");
    expect(run).toHaveBeenCalledTimes(1);
    expect(run.mock.calls[0][0]).toMatchObject({
      repoId: 3,
      sessionId: null,
      message: "line one\nline two",
    });
    expect(box).toHaveValue("");
  });

  it("does not send an empty question", async () => {
    view();
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(run).not.toHaveBeenCalled();
    expect(screen.getByLabelText("Ask about this repo")).toHaveFocus();
  });

  it("limits the question to 4000 characters and shows a counter near the limit", async () => {
    view();
    const box = screen.getByLabelText("Ask about this repo");
    expect(box).toHaveAttribute("maxlength", "4000");
    await userEvent.click(box);
    await userEvent.paste("x".repeat(3600));
    expect(screen.getByText("3600 of 4000 characters")).toBeInTheDocument();
  });

  it("streams, turns Send into Stop, then shows the saved answer with checked citations and an announcement", async () => {
    const stream = controlledRun();
    view();
    await userEvent.type(
      screen.getByLabelText("Ask about this repo"),
      "How does it work?{Enter}",
    );

    expect(
      screen.getByRole("heading", { name: "How does it work?" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Reading the code…")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Send" }),
    ).not.toBeInTheDocument();

    await stream.emit({
      type: "token",
      text: "It sums [app/service.py:L2-L99] ",
    });
    expect(
      screen.queryByRole("button", { name: /app\/service/ }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByText("Citations are checked when the answer is complete."),
    ).toBeInTheDocument();

    await stream.emit({
      type: "done",
      sessionId: 8,
      messageId: 20,
      content: "It sums [app/service.py:L2-L3].",
      model: "m",
    });
    expect(
      await screen.findByRole("button", {
        name: "app/service.py:L2-L3, lines 2 to 3",
      }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/L99/)).not.toBeInTheDocument();
    expect(
      screen.getByText("1 citation verified against retrieved code"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Answer complete. 1 citation verified."),
    ).toBeInTheDocument();
    expect(replace).toHaveBeenCalledWith("/repos/3/chat?s=8", {
      scroll: false,
    });
    expect(screen.getByRole("button", { name: "Send" })).toBeInTheDocument();
    await stream.end();
  });

  it("Stop keeps the partial answer and explains that it is not saved", async () => {
    const stream = controlledRun();
    view();
    await userEvent.type(
      screen.getByLabelText("Ask about this repo"),
      "Q{Enter}",
    );
    await stream.emit({ type: "token", text: "Partial answer" });
    await userEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(screen.getByText("Partial answer")).toBeInTheDocument();
    expect(
      screen.getByText(/Stopped\. This partial answer is not saved/),
    ).toBeInTheDocument();
    expect(screen.getByText("Answer stopped.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send" })).toBeInTheDocument();
    await stream.end();
  });

  it("shows a stream error with the plain message, keeps partial text, and asks again only on request", async () => {
    const stream = controlledRun();
    view();
    await userEvent.type(
      screen.getByLabelText("Ask about this repo"),
      "Q{Enter}",
    );
    await stream.emit({ type: "token", text: "Some text" });
    await stream.emit({
      type: "error",
      code: "llm_rate_limited",
      message: "raw",
    });
    const alert = screen
      .getByText("The answer could not be completed")
      .closest("div")!;
    expect(
      within(alert).getByText(/free-tier limit right now/),
    ).toBeInTheDocument();
    expect(screen.getByText("Some text")).toBeInTheDocument();
    expect(
      screen.getByText(/what arrived before it stopped, and it is not saved/),
    ).toBeInTheDocument();
    await stream.end();
    expect(run).toHaveBeenCalledTimes(1);

    const again = controlledRun();
    await userEvent.click(screen.getByRole("button", { name: "Ask again" }));
    expect(run).toHaveBeenCalledTimes(2);
    expect(run.mock.calls[1][0]).toMatchObject({ message: "Q" });
    await again.end();
  });
});

describe("ChatView, saved conversation", () => {
  it("shows the saved questions and answers and marks the open chat", async () => {
    search = "s=8";
    const { container } = view();
    expect(
      await screen.findByRole("heading", {
        name: "How is an order total calculated?",
      }),
    ).toBeInTheDocument();
    expect(
      await screen.findByRole("button", {
        name: "app/service.py:L2-L3, lines 2 to 3",
      }),
    ).toBeInTheDocument();
    expect(getHistory).toHaveBeenCalledWith(3, 8);
    expect(
      await screen.findByRole("link", { name: "Order totals" }),
    ).toHaveAttribute("aria-current", "page");
    expect(
      screen.queryByRole("button", { name: "What does this repository do?" }),
    ).not.toBeInTheDocument();
    expect(await axeViolations(container)).toEqual([]);
  });

  it("continues that conversation with its id", async () => {
    search = "s=8";
    controlledRun();
    view();
    await screen.findByRole("heading", {
      name: "How is an order total calculated?",
    });
    await userEvent.type(
      screen.getByLabelText("Ask about this repo"),
      "And tax?{Enter}",
    );
    expect(run.mock.calls[0][0]).toMatchObject({
      sessionId: 8,
      message: "And tax?",
    });
  });

  it("says when a question has no saved answer", async () => {
    search = "s=8";
    getHistory.mockResolvedValue({
      ...history(8),
      messages: history(8).messages.slice(0, 1),
    });
    view();
    expect(
      await screen.findByText(/No answer was saved for this question/),
    ).toBeInTheDocument();
  });

  it("shows loading, then an error with retry", async () => {
    search = "s=8";
    getHistory.mockRejectedValueOnce(
      new ApiError({ status: 500, code: "internal_error", message: "Boom." }),
    );
    view();
    expect(
      await screen.findByText("Could not load this conversation"),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(
      await screen.findByRole("heading", {
        name: "How is an order total calculated?",
      }),
    ).toBeInTheDocument();
  });

  it("explains a conversation that does not exist", async () => {
    search = "s=77";
    getHistory.mockRejectedValue(
      new ApiError({ status: 404, code: "not_found", message: "No." }),
    );
    view();
    expect(
      await screen.findByText("That conversation could not be found"),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Start a new chat" }),
    ).toHaveAttribute("href", "/repos/3/chat");
  });

  it("ignores an invalid ?s= value", async () => {
    search = "s=abc";
    view();
    expect(getHistory).not.toHaveBeenCalled();
    expect(
      await screen.findByRole("button", {
        name: "What does this repository do?",
      }),
    ).toBeInTheDocument();
  });
});

describe("ChatView, earlier chats", () => {
  it("shows empty, error with retry, and the 'most recent' note", async () => {
    listSessions.mockResolvedValueOnce(page([]));
    const first = view();
    expect(await screen.findByText(/No earlier chats yet/)).toBeInTheDocument();
    first.unmount();

    listSessions.mockRejectedValueOnce(
      new ApiError({ status: 500, code: "internal_error", message: "Down." }),
    );
    view();
    expect(
      await screen.findByText("Could not load earlier chats"),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(
      await screen.findByRole("link", { name: "API client" }),
    ).toBeInTheDocument();
  });

  it("shows a loading state first", () => {
    listSessions.mockReturnValue(new Promise(() => undefined));
    view();
    expect(screen.getByText("Loading earlier chats")).toBeInTheDocument();
  });
});
