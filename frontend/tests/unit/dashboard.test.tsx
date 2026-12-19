import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Dashboard } from "@/components/repos/dashboard";
import { ApiError } from "@/lib/api/error";
import { api } from "@/lib/api/endpoints";
import { axeViolations } from "../helpers/axe";
import { makeRepo, renderWithClient } from "../helpers/render";

const push = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push }),
  usePathname: () => "/repos",
}));
vi.mock("@/lib/api/endpoints", async (original) => {
  const real = await original<typeof import("@/lib/api/endpoints")>();
  return {
    ...real,
    api: {
      ...real.api,
      listRepos: vi.fn(),
      addRepo: vi.fn(),
      removeRepo: vi.fn(),
    },
  };
});

const listRepos = vi.mocked(api.listRepos);
const addRepo = vi.mocked(api.addRepo);
const removeRepo = vi.mocked(api.removeRepo);

const page = (items: ReturnType<typeof makeRepo>[]) => ({
  items,
  total: items.length,
  limit: 100,
  offset: 0,
});

beforeEach(() => {
  vi.resetAllMocks();
});

const apiError = (
  status: number,
  code: string,
  message: string,
  retryAfterSeconds?: number,
) => new ApiError({ status, code, message, retryAfterSeconds });

describe("Dashboard states", () => {
  it("shows a loading status first", async () => {
    listRepos.mockReturnValue(new Promise(() => undefined));
    renderWithClient(<Dashboard />);
    expect(screen.getByRole("status")).toHaveTextContent(
      "Loading your repositories",
    );
    expect(
      screen.getByRole("heading", { level: 1, name: "Repositories" }),
    ).toBeInTheDocument();
  });

  it("shows the first-visit empty state with the add form and examples", async () => {
    listRepos.mockResolvedValue(page([]));
    const { container } = renderWithClient(<Dashboard />);
    expect(
      await screen.findByRole("heading", { name: "Add your first repository" }),
    ).toBeInTheDocument();
    expect(screen.getAllByRole("textbox")).toHaveLength(1);
    expect(
      screen.getByRole("button", { name: "Add repository" }),
    ).toBeInTheDocument();
    expect(await axeViolations(container)).toEqual([]);

    await userEvent.click(
      screen.getByRole("button", { name: "pallets/click" }),
    );
    expect(screen.getByRole("textbox")).toHaveValue(
      "https://github.com/pallets/click",
    );
    expect(screen.getByRole("textbox")).toHaveFocus();
  });

  it("shows an error with a retry that works", async () => {
    listRepos.mockRejectedValueOnce(
      apiError(
        503,
        "service_unavailable",
        "GitWise is temporarily unavailable.",
      ),
    );
    listRepos.mockResolvedValueOnce(page([makeRepo()]));
    const { container } = renderWithClient(<Dashboard />);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Could not load your repositories");
    expect(alert).toHaveTextContent("GitWise is temporarily unavailable.");
    expect(await axeViolations(container)).toEqual([]);

    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(
      await screen.findByRole("link", { name: "example/sample" }),
    ).toBeInTheDocument();
  });

  it("lists repositories with status, languages and counts", async () => {
    listRepos.mockResolvedValue(
      page([
        makeRepo({ id: 1 }),
        makeRepo({
          id: 2,
          owner: "pallets",
          name: "flask",
          file_count: 486,
          chunk_count: 3912,
          languages: ["python"],
          job: { stage: "embedding", progress: 62 },
        }),
        makeRepo({
          id: 3,
          owner: "acme",
          name: "huge-repo",
          status: "failed",
          file_count: 0,
          chunk_count: 0,
          languages: [],
          description: null,
          indexed_at: null,
          job: {
            stage: "failed",
            error_code: "repo_too_large",
            too_large: true,
            error: "Over the 50 MB limit. Try a smaller repository.",
          },
        }),
        makeRepo({
          id: 4,
          owner: "x",
          name: "broken",
          status: "failed",
          job: {
            stage: "failed",
            error: "The repository could not be downloaded.",
          },
        }),
      ]),
    );
    const { container } = renderWithClient(<Dashboard />);
    const table = await screen.findByRole("table", {
      name: "Your repositories",
    });

    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(5);
    expect(
      within(rows[1]).getByRole("link", { name: "example/sample" }),
    ).toHaveAttribute("href", "/repos/1");
    expect(within(rows[1]).getByText("Ready")).toBeInTheDocument();
    expect(within(rows[1]).getByText("Python, TypeScript")).toBeInTheDocument();

    const bar = within(rows[2]).getByRole("progressbar", {
      name: "pallets/flask indexing progress",
    });
    expect(bar).toHaveAttribute("aria-valuenow", "62");
    expect(bar).toHaveAttribute("aria-valuetext", "Embedding, 62%");
    expect(
      within(rows[2]).getByText("Browsing works while embedding finishes."),
    ).toBeInTheDocument();
    expect(within(rows[2]).getByText("486")).toBeInTheDocument();
    expect(within(rows[2]).getByText("3,912")).toBeInTheDocument();

    expect(within(rows[3]).getByText("Too large")).toBeInTheDocument();
    expect(
      within(rows[3]).getByText(
        "Over the 50 MB limit. Try a smaller repository.",
      ),
    ).toBeInTheDocument();
    expect(within(rows[3]).getByText("Not indexed")).toBeInTheDocument();

    expect(within(rows[4]).getByText("Failed")).toBeInTheDocument();
    expect(
      within(rows[4]).getByText("The repository could not be downloaded."),
    ).toBeInTheDocument();

    expect(await axeViolations(container)).toEqual([]);
  });

  it("shows the quota notice in amber, not as an error", async () => {
    listRepos.mockResolvedValue(
      page([
        makeRepo({
          id: 2,
          owner: "pallets",
          name: "flask",
          job: {
            stage: "embedding",
            progress: 62,
            error_code: "waiting_for_quota",
            error: "paused",
          },
        }),
      ]),
    );
    const { container } = renderWithClient(<Dashboard />);
    const notice = await screen
      .findByRole("status", { name: "" })
      .catch(() => null);
    void notice;
    expect(
      await screen.findByText(
        /pallets\/flask is waiting for free-tier API quota\. Embedding resumes automatically/,
      ),
    ).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByText("Waiting for quota")).toBeInTheDocument();
    expect(await axeViolations(container)).toEqual([]);
  });

  it("says when the list is longer than one page", async () => {
    listRepos.mockResolvedValue({
      items: [makeRepo()],
      total: 150,
      limit: 100,
      offset: 0,
    });
    renderWithClient(<Dashboard />);
    expect(
      await screen.findByText("Showing the 1 most recent of 150 repositories."),
    ).toBeInTheDocument();
  });
});

describe("Adding a repository", () => {
  async function setup() {
    listRepos.mockResolvedValue(page([makeRepo()]));
    const view = renderWithClient(<Dashboard />);
    await screen.findByRole("table");
    return view;
  }

  it("rejects an invalid URL before any request, with focus back in the field", async () => {
    await setup();
    await userEvent.type(screen.getByRole("textbox"), "https://gitlab.com/a/b");
    await userEvent.click(
      screen.getByRole("button", { name: "Add repository" }),
    );
    expect(addRepo).not.toHaveBeenCalled();
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Only github.com repositories are supported.",
    );
    expect(screen.getByRole("textbox")).toHaveFocus();
  });

  it("sends a normalized URL and opens the repository", async () => {
    addRepo.mockResolvedValue({
      job_id: 9,
      repo_id: 7,
      repo: makeRepo({ id: 7 }),
    });
    await setup();
    await userEvent.type(
      screen.getByRole("textbox"),
      "https://github.com/pallets/flask.git{Enter}",
    );
    await waitFor(() => expect(push).toHaveBeenCalledWith("/repos/7"));
    expect(addRepo).toHaveBeenCalledWith("https://github.com/pallets/flask");
    // The list is fetched again so the new row is there when the person comes back.
    await waitFor(() => expect(listRepos.mock.calls.length).toBeGreaterThan(1));
  });

  it("shows a pending state and ignores a second submit", async () => {
    let finish: (value: Awaited<ReturnType<typeof api.addRepo>>) => void = () =>
      undefined;
    addRepo.mockReturnValue(new Promise((resolve) => (finish = resolve)));
    await setup();
    await userEvent.type(screen.getByRole("textbox"), "https://github.com/a/b");
    await userEvent.click(
      screen.getByRole("button", { name: "Add repository" }),
    );
    const pending = await screen.findByRole("button", { name: "Adding…" });
    expect(pending).toHaveAttribute("aria-disabled", "true");
    await userEvent.click(pending);
    expect(addRepo).toHaveBeenCalledTimes(1);
    finish({ job_id: 1, repo_id: 2, repo: makeRepo({ id: 2 }) });
  });

  it("shows the server's message for a repository that is too large (422)", async () => {
    addRepo.mockRejectedValue(
      apiError(
        422,
        "repo_too_large",
        "This repository is 80 MB. The limit is 50 MB.",
      ),
    );
    await setup();
    await userEvent.type(
      screen.getByRole("textbox"),
      "https://github.com/a/b{Enter}",
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This repository is 80 MB. The limit is 50 MB.",
    );
    expect(screen.getByRole("textbox")).toHaveFocus();
    expect(push).not.toHaveBeenCalled();
  });

  it("says how long to wait after a rate limit (429)", async () => {
    addRepo.mockRejectedValue(apiError(429, "rate_limited", "Slow down.", 42));
    await setup();
    await userEvent.type(
      screen.getByRole("textbox"),
      "https://github.com/a/b{Enter}",
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Too many imports. Try again in 42 seconds.",
    );
  });

  it("explains a repository that was not found, mentioning public only", async () => {
    addRepo.mockRejectedValue(
      apiError(404, "repo_not_found", "Repository not found. Check the URL."),
    );
    await setup();
    await userEvent.type(
      screen.getByRole("textbox"),
      "https://github.com/a/b{Enter}",
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Only public repositories are supported.",
    );
  });

  it("clears the error as soon as the person edits the field", async () => {
    await setup();
    await userEvent.click(
      screen.getByRole("button", { name: "Add repository" }),
    );
    expect(screen.getByRole("alert")).toBeInTheDocument();
    await userEvent.type(screen.getByRole("textbox"), "h");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("Removing a repository", () => {
  it("asks first, and keeps the repository when the person says Keep", async () => {
    listRepos.mockResolvedValue(page([makeRepo({ id: 1 })]));
    renderWithClient(<Dashboard />);
    await userEvent.click(
      await screen.findByRole("button", {
        name: "Remove example/sample from my list",
      }),
    );
    expect(screen.getByText("Remove from your list?")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Keep" }));
    expect(removeRepo).not.toHaveBeenCalled();
    await waitFor(() =>
      expect(
        screen.getByRole("button", {
          name: "Remove example/sample from my list",
        }),
      ).toHaveFocus(),
    );
  });

  it("removes the repository and refreshes the list", async () => {
    listRepos.mockResolvedValueOnce(
      page([makeRepo({ id: 1 }), makeRepo({ id: 2, name: "other" })]),
    );
    listRepos.mockResolvedValueOnce(page([makeRepo({ id: 2, name: "other" })]));
    removeRepo.mockResolvedValue(undefined);
    renderWithClient(<Dashboard />);
    await userEvent.click(
      await screen.findByRole("button", {
        name: "Remove example/sample from my list",
      }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Confirm removing example/sample" }),
    );
    expect(removeRepo).toHaveBeenCalledWith(1);
    await waitFor(() =>
      expect(
        screen.queryByRole("link", { name: "example/sample" }),
      ).not.toBeInTheDocument(),
    );
    expect(
      screen.getByRole("link", { name: "example/other" }),
    ).toBeInTheDocument();
  });

  it("shows an error and keeps the row when removing fails", async () => {
    listRepos.mockResolvedValue(page([makeRepo({ id: 1 })]));
    removeRepo.mockRejectedValue(
      apiError(404, "not_found", "That repository is not in your list."),
    );
    renderWithClient(<Dashboard />);
    await userEvent.click(
      await screen.findByRole("button", {
        name: "Remove example/sample from my list",
      }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Confirm removing example/sample" }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "That repository is not in your list.",
    );
    expect(
      screen.getByRole("link", { name: "example/sample" }),
    ).toBeInTheDocument();
  });
});
