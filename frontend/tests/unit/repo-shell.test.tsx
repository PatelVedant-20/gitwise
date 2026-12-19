import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { TabGate } from "@/components/repos/tab-gate";
import { parseRepoId, RepoShell } from "@/components/repos/repo-shell";
import { ApiError } from "@/lib/api/error";
import { api } from "@/lib/api/endpoints";
import { axeViolations } from "../helpers/axe";
import { makeRepo, renderWithClient } from "../helpers/render";

let pathname = "/repos/3";
vi.mock("next/navigation", () => ({
  usePathname: () => pathname,
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("@/lib/api/endpoints", async (original) => {
  const real = await original<typeof import("@/lib/api/endpoints")>();
  return {
    ...real,
    api: { ...real.api, getRepo: vi.fn(), listRepos: vi.fn() },
  };
});
vi.mock("@/lib/repos/follow-job", async (original) => {
  const real = await original<typeof import("@/lib/repos/follow-job")>();
  return {
    ...real,
    followJob: vi.fn(() => new Promise<void>(() => undefined)),
  };
});

const getRepo = vi.mocked(api.getRepo);

function renderShell(
  id = "3",
  child = (
    <TabGate section="chat" title="Chat">
      <p>Chat body</p>
    </TabGate>
  ),
) {
  return renderWithClient(<RepoShell id={id}>{child}</RepoShell>);
}

beforeEach(() => {
  pathname = "/repos/3";
  getRepo.mockReset();
});

describe("parseRepoId", () => {
  it.each([
    ["3", 3],
    ["120", 120],
    ["abc", null],
    ["0", null],
    ["-1", null],
    ["1.5", null],
    ["03", null],
    ["1e3", null],
    ["99999999999", null],
  ])("%s -> %s", (value, expected) =>
    expect(parseRepoId(value)).toBe(expected),
  );
});

describe("RepoShell", () => {
  it("shows a loading status first", async () => {
    getRepo.mockReturnValue(new Promise(() => undefined));
    renderShell();
    expect(await screen.findByRole("status")).toHaveTextContent(
      "Loading the repository",
    );
  });

  it("shows the name, status, short commit and tabs for a ready repository", async () => {
    getRepo.mockResolvedValue(
      makeRepo({
        id: 3,
        owner: "pallets",
        name: "flask",
        commit_sha: "a1b2c3d4e5f6",
      }),
    );
    const { container } = renderShell();
    const heading = await screen.findByRole("heading", { level: 1 });
    expect(heading).toHaveTextContent("pallets / flask");
    expect(screen.getByText("Ready")).toBeInTheDocument();
    expect(screen.getByText("a1b2c3d")).toHaveAttribute(
      "title",
      "a1b2c3d4e5f6",
    );
    expect(screen.getByText(/Indexed 5 min ago/)).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "All repositories" }),
    ).toHaveAttribute("href", "/repos");

    const tabs = screen.getByRole("navigation", {
      name: "Repository sections",
    });
    expect(
      within(tabs)
        .getAllByRole("link")
        .map((a) => a.textContent),
    ).toEqual(["Overview", "Chat", "Files", "Graph", "Analysis"]);
    expect(within(tabs).getByRole("link", { name: "Files" })).toHaveAttribute(
      "href",
      "/repos/3/files",
    );
    expect(
      within(tabs).getByRole("link", { name: "Overview" }),
    ).toHaveAttribute("href", "/repos/3");
    expect(await axeViolations(container)).toEqual([]);
  });

  it("marks the current tab", async () => {
    pathname = "/repos/3/files";
    getRepo.mockResolvedValue(makeRepo({ id: 3 }));
    renderShell();
    const tabs = await screen.findByRole("navigation", {
      name: "Repository sections",
    });
    expect(within(tabs).getByRole("link", { name: "Files" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(
      within(tabs).getByRole("link", { name: "Overview" }),
    ).not.toHaveAttribute("aria-current");
  });

  it("marks only Overview on the overview page, not every tab under /repos/3", async () => {
    getRepo.mockResolvedValue(makeRepo({ id: 3 }));
    renderShell();
    const tabs = await screen.findByRole("navigation", {
      name: "Repository sections",
    });
    expect(
      within(tabs).getByRole("link", { name: "Overview" }),
    ).toHaveAttribute("aria-current", "page");
    expect(
      within(tabs)
        .getAllByRole("link")
        .filter((a) => a.hasAttribute("aria-current")),
    ).toHaveLength(1);
  });

  it("shows a progress bar and a status line while indexing, with chat held back", async () => {
    getRepo.mockResolvedValue(
      makeRepo({
        id: 3,
        status: "ready",
        job: { stage: "embedding", progress: 62 },
        indexed_at: null,
      }),
    );
    const { container } = renderShell();
    const bar = await screen.findByRole("progressbar", {
      name: "example/sample indexing progress",
    });
    expect(bar).toHaveAttribute("aria-valuenow", "62");
    expect(bar).toHaveAttribute("aria-valuetext", "Embedding, 62%");
    expect(
      screen.getByText(/You can browse the files while this finishes/),
    ).toBeInTheDocument();
    expect(screen.getByText(/Started/)).toBeInTheDocument();
    // The chat section explains why it is not open yet.
    expect(
      screen.getByText("Chat opens when embedding finishes"),
    ).toBeInTheDocument();
    expect(await axeViolations(container)).toEqual([]);
  });

  it("shows the quota wait as an amber notice, not an error", async () => {
    getRepo.mockResolvedValue(
      makeRepo({
        id: 3,
        job: {
          stage: "embedding",
          progress: 40,
          error_code: "waiting_for_quota",
        },
      }),
    );
    const { container } = renderShell();
    expect(
      await screen.findAllByText(/Waiting for free-tier API quota/),
    ).not.toHaveLength(0);
    expect(
      screen.getByText(/Embedding resumes automatically/),
    ).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(await axeViolations(container)).toEqual([]);
  });

  it("shows a failed import as an error with the job's message", async () => {
    getRepo.mockResolvedValue(
      makeRepo({
        id: 3,
        status: "failed",
        job: {
          stage: "failed",
          error: "The repository could not be downloaded.",
        },
      }),
    );
    renderShell();
    const alerts = await screen.findAllByRole("alert");
    expect(alerts[0]).toHaveTextContent("Indexing failed");
    expect(alerts[0]).toHaveTextContent(
      "The repository could not be downloaded.",
    );
  });

  it("shows too large clearly", async () => {
    getRepo.mockResolvedValue(
      makeRepo({
        id: 3,
        status: "failed",
        job: {
          stage: "failed",
          error_code: "repo_too_large",
          too_large: true,
          error: "Over the 50 MB limit.",
        },
      }),
    );
    renderShell();
    expect(await screen.findByText("Too large")).toBeInTheDocument();
    // The label and its title appear once, in the header. The section only explains.
    expect(screen.getAllByText("Too large")).toHaveLength(1);
    expect(screen.getAllByText("This repository is too large")).toHaveLength(1);
    const section = screen
      .getByRole("heading", { name: "Chat" })
      .closest("section") as HTMLElement;
    expect(
      within(section).getByText(
        /Over the 50 MB limit\. Try a smaller repository\./,
      ),
    ).toBeInTheDocument();
    expect(within(section).queryByText(/too large/i)).not.toBeInTheDocument();
  });

  it("says when the repository is not found", async () => {
    getRepo.mockRejectedValue(
      new ApiError({
        status: 404,
        code: "not_found",
        message: "Repository not found.",
      }),
    );
    const { container } = renderShell();
    expect(
      await screen.findByRole("heading", {
        level: 1,
        name: "Repository not found",
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Back to repositories" }),
    ).toHaveAttribute("href", "/repos");
    expect(await axeViolations(container)).toEqual([]);
  });

  it("treats a nonsense id as not found without calling the API", async () => {
    renderShell("abc");
    expect(
      await screen.findByRole("heading", { name: "Repository not found" }),
    ).toBeInTheDocument();
    expect(getRepo).not.toHaveBeenCalled();
  });

  it("shows an error with a retry for other failures", async () => {
    getRepo.mockRejectedValueOnce(
      new ApiError({
        status: 503,
        code: "x",
        message: "GitWise is temporarily unavailable.",
      }),
    );
    getRepo.mockResolvedValueOnce(makeRepo({ id: 3 }));
    renderShell();
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Could not load this repository");
    expect(alert).toHaveTextContent("GitWise is temporarily unavailable.");
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() =>
      expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
        "example / sample",
      ),
    );
  });

  it("renders the section's page when it is available", async () => {
    getRepo.mockResolvedValue(makeRepo({ id: 3 }));
    renderShell();
    expect(await screen.findByText("Chat body")).toBeInTheDocument();
  });
});
