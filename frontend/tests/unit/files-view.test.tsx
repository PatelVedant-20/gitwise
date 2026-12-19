import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { FilesView } from "@/components/files/files-view";
import { RepoProvider } from "@/components/repos/repo-context";
import { ApiError } from "@/lib/api/error";
import { api } from "@/lib/api/endpoints";
import type { Tree, TreeNode } from "@/lib/api/types";
import { axeViolations } from "../helpers/axe";
import { makeRepo, renderWithClient } from "../helpers/render";

let search = "";
const push = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push }),
  useSearchParams: () => new URLSearchParams(search),
  usePathname: () => "/repos/3/files",
}));
vi.mock("@/lib/api/endpoints", async (original) => {
  const real = await original<typeof import("@/lib/api/endpoints")>();
  return {
    ...real,
    api: {
      ...real.api,
      getTree: vi.fn(),
      getFile: vi.fn(),
      explainFile: vi.fn(),
    },
  };
});
const getTree = vi.mocked(api.getTree);
const getFile = vi.mocked(api.getFile);
const explainFile = vi.mocked(api.explainFile);

const f = (path: string): TreeNode => ({
  name: path.split("/").pop()!,
  path,
  kind: "file",
  loc: 5,
  language: "python",
});
const d = (path: string, children: TreeNode[]): TreeNode => ({
  name: path.split("/").pop()!,
  path,
  kind: "dir",
  loc: 5,
  children,
});
const tree = (children: TreeNode[], count = 4): Tree => ({
  repo_id: 3,
  file_count: count,
  root: { name: "", path: "", kind: "dir", loc: 0, children },
});
const TREE = tree([
  d("app", [f("app/main.py"), f("app/service.py")]),
  d("web", [f("web/api.ts")]),
  f("README.md"),
]);

const content = Array.from({ length: 19 }, (_, i) => `line ${i + 1}`).join(
  "\n",
);
const fileOf = (path: string, over: object = {}) => ({
  path,
  language: "python",
  loc: 19,
  content,
  truncated: false,
  complexity: null,
  churn: null,
  ...over,
});

function view() {
  return renderWithClient(
    <RepoProvider
      value={{ repo: makeRepo({ id: 3 }), mode: "static" as never }}
    >
      <FilesView />
    </RepoProvider>,
  );
}

beforeEach(() => {
  search = "";
  window.location.hash = "";
  push.mockReset();
  getTree.mockReset().mockResolvedValue(TREE);
  getFile
    .mockReset()
    .mockImplementation((_r, path) => Promise.resolve(fileOf(path)));
});

describe("FilesView, tree", () => {
  it("shows the folders closed, with tree semantics, and no axe violations", async () => {
    const { container } = view();
    const tree = await screen.findByRole("tree", { name: "Repository files" });
    const items = within(tree).getAllByRole("treeitem");
    expect(items.map((i) => i.textContent)).toEqual([
      "▸app/",
      "▸web/",
      "README.md",
    ]);
    expect(items[0]).toHaveAttribute("aria-expanded", "false");
    expect(items[0]).toHaveAttribute("aria-level", "1");
    expect(items[2]).not.toHaveAttribute("aria-expanded");
    expect(
      screen.getByText("Choose a file to read it here."),
    ).toBeInTheDocument();
    expect(await axeViolations(container)).toEqual([]);
  });

  it("has one tab stop, and moves with the arrow keys", async () => {
    view();
    const tree = await screen.findByRole("tree");
    const items = () => within(tree).getAllByRole("treeitem");
    expect(items().filter((i) => i.tabIndex === 0)).toHaveLength(1);

    await userEvent.tab(); // search box
    await userEvent.tab(); // the tree
    expect(items()[0]).toHaveFocus();

    await userEvent.keyboard("{ArrowRight}"); // open app
    expect(items().map((i) => i.getAttribute("data-path"))).toEqual([
      "app",
      "app/main.py",
      "app/service.py",
      "web",
      "README.md",
    ]);
    await userEvent.keyboard("{ArrowRight}"); // into the folder
    expect(items()[1]).toHaveFocus();
    await userEvent.keyboard("{ArrowDown}{ArrowDown}");
    expect(items()[3]).toHaveFocus(); // web
    await userEvent.keyboard("{End}");
    expect(items().at(-1)).toHaveFocus();
    await userEvent.keyboard("{Home}");
    expect(items()[0]).toHaveFocus();
    await userEvent.keyboard("{ArrowDown}{ArrowLeft}"); // child -> its folder
    expect(items()[0]).toHaveFocus();
    await userEvent.keyboard("{ArrowLeft}"); // close it
    expect(items()[0]).toHaveAttribute("aria-expanded", "false");
  });

  it("opens a folder with Enter and a file with Enter, using the address", async () => {
    view();
    await screen.findByRole("tree");
    await userEvent.tab();
    await userEvent.tab();
    await userEvent.keyboard("{Enter}");
    expect(screen.getByRole("treeitem", { name: /app\// })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    await userEvent.keyboard("{ArrowDown}{Enter}");
    expect(push).toHaveBeenCalledWith("/repos/3/files?path=app%2Fmain.py", {
      scroll: false,
    });
  });

  it("opens a file by clicking it, and a folder by clicking it", async () => {
    view();
    await userEvent.click(
      await screen.findByRole("treeitem", { name: "README.md" }),
    );
    expect(push).toHaveBeenCalledWith("/repos/3/files?path=README.md", {
      scroll: false,
    });
    await userEvent.click(screen.getByRole("treeitem", { name: /web\// }));
    expect(
      screen.getByRole("treeitem", { name: "api.ts" }),
    ).toBeInTheDocument();
  });

  it("opens the folders above a file linked by address, and marks it selected", async () => {
    search = "path=app%2Fservice.py";
    view();
    const item = await screen.findByRole("treeitem", { name: "service.py" });
    expect(item).toHaveAttribute("aria-selected", "true");
    expect(item).toHaveAttribute("aria-level", "2");
    expect(screen.getByRole("treeitem", { name: /app\// })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
  });

  it("searches, opens matching folders, and announces the count", async () => {
    view();
    await screen.findByRole("tree");
    await userEvent.type(
      screen.getByRole("searchbox", { name: "Search files" }),
      "serv",
    );
    expect(
      within(screen.getByRole("tree"))
        .getAllByRole("treeitem")
        .map((i) => i.getAttribute("data-path")),
    ).toEqual(["app", "app/service.py"]);
    expect(screen.getByText("1 file matches")).toBeInTheDocument();
    await userEvent.type(screen.getByRole("searchbox"), "zzz");
    expect(screen.getByText(/No files match/)).toBeInTheDocument();
    expect(screen.getByText("0 files match")).toBeInTheDocument();
  });

  it("shows loading, error with retry, and empty", async () => {
    getTree.mockRejectedValueOnce(
      new ApiError({ status: 500, code: "internal_error", message: "Down." }),
    );
    const first = view();
    expect(screen.getByText("Loading files")).toBeInTheDocument();
    expect(
      await screen.findByText("Could not load the files"),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("tree")).toBeInTheDocument();
    first.unmount();

    getTree.mockResolvedValue(tree([], 0));
    view();
    expect(
      await screen.findByText(/No readable files were found/),
    ).toBeInTheDocument();
  });
});

describe("FilesView, file", () => {
  it("shows the file with language and line count, from ?path=", async () => {
    search = "path=app%2Fservice.py";
    const { container } = view();
    expect(
      await screen.findByRole("heading", { name: "app/service.py" }),
    ).toBeInTheDocument();
    expect(await screen.findByText("Python, 19 lines")).toBeInTheDocument();
    const region = screen.getByRole("region", { name: "app/service.py" });
    expect(region).toHaveTextContent("line 19");
    expect(getFile).toHaveBeenCalledWith(3, "app/service.py");
    expect(await axeViolations(container)).toEqual([]);
  });

  it("highlights the range from #L8-L13", async () => {
    search = "path=app%2Fservice.py";
    window.location.hash = "#L8-L13";
    view();
    const region = await screen.findByRole("region", {
      name: "app/service.py",
    });
    await waitFor(() =>
      expect(region.querySelectorAll("[data-cited]")).toHaveLength(6),
    );
    expect(screen.getByText(/Cited lines 8 to 13:/)).toBeInTheDocument();
  });

  it("says when the linked lines are past the end", async () => {
    search = "path=app%2Fservice.py";
    window.location.hash = "#L90-L99";
    view();
    expect(
      await screen.findByText(/The linked lines are past the end of this file/),
    ).toBeInTheDocument();
  });

  it("explains a file that is not available (binary or over the limit)", async () => {
    search = "path=logo.png";
    getFile.mockRejectedValue(
      new ApiError({ status: 404, code: "not_found", message: "No." }),
    );
    view();
    expect(
      await screen.findByText("This file is not available"),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        /Binary files, and files over the size limit, are not read/,
      ),
    ).toBeInTheDocument();
  });

  it("shows a load error with retry", async () => {
    search = "path=a.py";
    getFile.mockRejectedValueOnce(
      new ApiError({ status: 500, code: "internal_error", message: "Down." }),
    );
    view();
    expect(
      await screen.findByText("Could not load this file"),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(
      await screen.findByRole("region", { name: "a.py" }),
    ).toBeInTheDocument();
  });

  it("says when only the start of a large file was kept", async () => {
    search = "path=big.py";
    getFile.mockResolvedValue(fileOf("big.py", { truncated: true, loc: 9000 }));
    view();
    expect(
      await screen.findByText("Only the start of this file is shown"),
    ).toBeInTheDocument();
    expect(screen.getByText("Python, 9,000 lines")).toBeInTheDocument();
  });

  it("says when a file is empty and shows loading first", async () => {
    search = "path=empty.py";
    getFile.mockResolvedValue(fileOf("empty.py", { content: "", loc: 0 }));
    view();
    expect(screen.getByText("Loading empty.py")).toBeInTheDocument();
    expect(await screen.findByText("This file is empty.")).toBeInTheDocument();
  });

  it("renders a 5,000 line file without drawing every line", async () => {
    search = "path=big.py";
    const big = Array.from({ length: 5000 }, (_, i) => `l${i + 1}`).join("\n");
    getFile.mockResolvedValue(fileOf("big.py", { content: big, loc: 5000 }));
    view();
    const region = await screen.findByRole("region", { name: "big.py" });
    expect(region.querySelectorAll("[data-line]").length).toBeLessThan(300);
  });
});

const explanation = (over: object = {}) => ({
  path: "app/service.py",
  explanation: "This module prices an order with `order_total`.",
  model: "m",
  cached: false,
  generated_at: null,
  ...over,
});

describe("FilesView, explain", () => {
  beforeEach(() => {
    search = "path=app%2Fservice.py";
  });

  it("asks only when the button is pressed, then shows the explanation and hides the button", async () => {
    explainFile.mockResolvedValue(explanation());
    view();
    await screen.findByRole("region", { name: "app/service.py" });
    expect(explainFile).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Explain file" }));
    expect(await screen.findByText("AI explanation")).toBeInTheDocument();
    expect(explainFile).toHaveBeenCalledExactlyOnceWith(3, "app/service.py");
    expect(screen.getByText("order_total").tagName).toBe("CODE");
    expect(screen.getByText("Explanation ready.")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Explain file" }),
    ).not.toBeInTheDocument();
  });

  it("shows a loading state while the explanation is being written", async () => {
    explainFile.mockReturnValue(new Promise(() => undefined));
    view();
    await userEvent.click(
      await screen.findByRole("button", { name: "Explain file" }),
    );
    expect(await screen.findByText("Explaining this file")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Explaining…" }),
    ).toBeInTheDocument();
  });

  it("says when the result was saved earlier", async () => {
    explainFile.mockResolvedValue(explanation({ cached: true }));
    view();
    await userEvent.click(
      await screen.findByRole("button", { name: "Explain file" }),
    );
    expect(
      await screen.findByText(/Saved from an earlier request/),
    ).toBeInTheDocument();
  });

  it.each([
    [404, /not in the index/],
    [422, /cannot be explained/],
    [429, /Try again in 30 seconds/],
    [503, /not available right now/],
  ])("explains a %i and lets the person try again", async (status, message) => {
    explainFile.mockRejectedValueOnce(
      new ApiError({
        status,
        code: "x",
        message: "raw",
        retryAfterSeconds: status === 429 ? 30 : undefined,
      }),
    );
    view();
    await userEvent.click(
      await screen.findByRole("button", { name: "Explain file" }),
    );
    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(screen.getByText("Could not explain this file")).toBeInTheDocument();

    explainFile.mockResolvedValue(explanation());
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("AI explanation")).toBeInTheDocument();
    expect(explainFile).toHaveBeenCalledTimes(2);
  });

  it("keeps the explanation when the same file is opened again", async () => {
    explainFile.mockResolvedValue(explanation());
    const first = view();
    await userEvent.click(
      await screen.findByRole("button", { name: "Explain file" }),
    );
    await screen.findByText("AI explanation");
    // Same query client, so the same cache.
    first.rerender(
      <QueryClientProvider client={first.client}>
        <RepoProvider
          value={{ repo: makeRepo({ id: 3 }), mode: "static" as never }}
        >
          <FilesView />
        </RepoProvider>
      </QueryClientProvider>,
    );
    expect(await screen.findByText("AI explanation")).toBeInTheDocument();
    expect(explainFile).toHaveBeenCalledTimes(1);
  });
});

describe("FilesView, lines and links", () => {
  beforeEach(() => {
    search = "path=app%2Fservice.py";
  });

  it("selecting a line number sets the address hash, and Shift extends it", async () => {
    const { container } = view();
    await screen.findByRole("region", { name: "app/service.py" });
    const gutter = (n: number) =>
      container.querySelector(`[data-line="${n}"] > span`)!;
    await userEvent.click(gutter(8));
    expect(window.location.hash).toBe("#L8");
    expect(
      await screen.findByRole("button", { name: "Copy link to L8" }),
    ).toBeInTheDocument();
    fireEvent.click(gutter(13), { shiftKey: true });
    expect(window.location.hash).toBe("#L8-L13");
    await waitFor(() =>
      expect(container.querySelectorAll("[data-cited]")).toHaveLength(6),
    );
    expect(
      screen.getByRole("button", { name: "Copy link to L8-L13" }),
    ).toBeInTheDocument();
  });

  it("selects lines from the keyboard with the Lines box, and rejects bad input", async () => {
    view();
    await screen.findByRole("region", { name: "app/service.py" });
    const box = screen.getByRole("textbox", { name: "Lines" });
    await userEvent.type(box, "8-13{Enter}");
    expect(window.location.hash).toBe("#L8-L13");
    await userEvent.clear(box);
    await userEvent.type(box, "500{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      /inside this file.*19 lines/,
    );
    expect(box).toHaveAttribute("aria-invalid", "true");
    expect(window.location.hash).toBe("#L8-L13");
    await userEvent.clear(box);
    await userEvent.keyboard("{Enter}");
    expect(window.location.hash).toBe("");
  });

  it("copies the link with the selected lines and confirms it for everyone", async () => {
    window.location.hash = "#L8-L13";
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });
    view();
    await userEvent.click(
      await screen.findByRole("button", { name: "Copy link to L8-L13" }),
    );
    expect(writeText).toHaveBeenCalledWith(
      expect.stringMatching(/^http.*#L8-L13$/),
    );
    expect(
      await screen.findByText("Link copied to lines 8 to 13."),
    ).toBeInTheDocument();
    expect(
      screen
        .getByText("Link copied to lines 8 to 13.")
        .closest("[role=status]"),
    ).not.toBeNull();
  });

  it("falls back to a box to copy from when the clipboard is blocked", async () => {
    window.location.hash = "#L12";
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: vi.fn().mockRejectedValue(new Error("denied")) },
      configurable: true,
    });
    view();
    await userEvent.click(
      await screen.findByRole("button", { name: "Copy link to L12" }),
    );
    const box = await screen.findByRole("textbox", {
      name: /Copy this link yourself/,
    });
    expect((box as HTMLInputElement).value).toMatch(/#L12$/);
    expect(box).toHaveAttribute("readonly");
    expect(screen.queryByText(/Link copied/)).not.toBeInTheDocument();
  });

  it("copies a plain file link when nothing is selected", async () => {
    view();
    expect(
      await screen.findByRole("button", { name: "Copy link to file" }),
    ).toBeInTheDocument();
  });
});
