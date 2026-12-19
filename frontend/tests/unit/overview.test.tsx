import { screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { RepoProvider } from "@/components/repos/repo-context";
import { Overview } from "@/components/repos/overview";
import { ApiError } from "@/lib/api/error";
import { api } from "@/lib/api/endpoints";
import type {
  Analysis,
  Architecture,
  RepoListItem,
  Summary,
} from "@/lib/api/types";
import { axeViolations } from "../helpers/axe";
import { makeRepo, renderWithClient } from "../helpers/render";

vi.mock("@/lib/api/endpoints", async (original) => {
  const real = await original<typeof import("@/lib/api/endpoints")>();
  return {
    ...real,
    api: {
      ...real.api,
      getSummary: vi.fn(),
      getArchitecture: vi.fn(),
      getAnalysis: vi.fn(),
    },
  };
});

const getSummary = vi.mocked(api.getSummary);
const getArchitecture = vi.mocked(api.getArchitecture);
const getAnalysis = vi.mocked(api.getAnalysis);

const summary: Summary = {
  repo_id: 3,
  status: "ready",
  overview:
    "A small order-pricing service. The Python backend in `app/` calculates totals.\n\nThe TypeScript client in `web/` formats prices.",
  stack: {
    languages: [
      { name: "python", loc: 100, share: 0.7 },
      { name: "typescript", loc: 40, share: 0.3 },
    ],
    frameworks: [],
    tools: [
      { name: "pytest", version: null, source: "requirements.txt" },
      { name: "pip", version: null, source: "requirements.txt" },
    ],
    manifests: ["requirements.txt"],
  },
  run_steps: [
    {
      label: "Install",
      command: "pip install -r requirements.txt",
      source: "requirements.txt",
    },
    {
      label: "Start",
      command: "uvicorn app.main:app --reload",
      source: "README.md",
    },
  ],
  generated_at: "2026-03-01T10:00:00Z",
};

const architecture: Architecture = {
  repo_id: 3,
  generated_at: null,
  source: "deterministic",
  depth: 1,
  truncated: false,
  connections: [],
  groups: [
    {
      id: "folder:app",
      path: "app",
      label: "app",
      description: "",
      files: 5,
      loc: 300,
      languages: ["python"],
      key_files: ["app/service.py", "app/models.py"],
    },
    {
      id: "folder:web",
      path: "web",
      label: "web",
      description: "",
      files: 3,
      loc: 100,
      languages: ["typescript"],
      key_files: ["web/api.ts"],
    },
  ],
};

const analysis = (total: number | null): Analysis =>
  ({
    repo_id: 3,
    run: null,
    commit_insights:
      total === null
        ? null
        : {
            window_weeks: 26,
            weekly: [],
            total_commits: total,
            last_activity: null,
            folders: [],
            file_churn: {},
            churn_window_days: 90,
            sampled_commits: total,
          },
    complexity: null,
    hotspots: null,
    risk: null,
    updated_at: {},
    notes: {},
  }) as Analysis;

function renderOverview(
  repo: RepoListItem = makeRepo({ id: 3, file_count: 14, chunk_count: 31 }),
) {
  return renderWithClient(
    <RepoProvider value={{ repo, mode: "idle" }}>
      <Overview />
    </RepoProvider>,
  );
}

/** The value shown beside a count label such as Files. */
const countOf = (label: string) =>
  (screen.getByText(label).closest("div") as HTMLElement).querySelector(
    "dd",
  ) as HTMLElement;

beforeEach(() => {
  getSummary.mockReset().mockResolvedValue(summary);
  getArchitecture.mockReset().mockResolvedValue(architecture);
  getAnalysis.mockReset().mockResolvedValue(analysis(9));
});

describe("Overview, repository ready", () => {
  it("shows the summary with inline code, the stack and the run commands", async () => {
    const { container } = renderOverview();
    expect(
      await screen.findByText(/A small order-pricing service\./),
    ).toBeInTheDocument();
    expect(screen.getByText("app/").tagName).toBe("CODE");
    expect(screen.getByText("web/").tagName).toBe("CODE");
    expect(
      screen.getByText("Python · TypeScript · pytest · pip"),
    ).toBeInTheDocument();

    expect(screen.getByLabelText("Command: Install")).toHaveTextContent(
      "pip install -r requirements.txt",
    );
    expect(screen.getByLabelText("Command: Start")).toHaveTextContent(
      "uvicorn app.main:app --reload",
    );
    expect(screen.getByText(/from requirements\.txt/)).toBeInTheDocument();
    expect(await axeViolations(container)).toEqual([]);
  });

  it("lists key files linking into the file browser, with their module", async () => {
    renderOverview();
    const link = await screen.findByRole("link", { name: "app/service.py" });
    expect(link).toHaveAttribute(
      "href",
      "/repos/3/files?path=app%2Fservice.py",
    );
    expect(
      screen.getByRole("link", { name: "web/api.ts" }),
    ).toBeInTheDocument();
  });

  it("shows files, chunks and commits, with the window for commits", async () => {
    renderOverview(makeRepo({ id: 3, file_count: 486, chunk_count: 3912 }));
    await screen.findByText("last 26 weeks");
    expect(countOf("Files")).toHaveTextContent("486");
    expect(countOf("Chunks")).toHaveTextContent("3,912");
    expect(countOf("Commits")).toHaveTextContent("9");
  });

  it("links the suggestions into chat with the question in the query string", async () => {
    renderOverview();
    const link = await screen.findByRole("link", {
      name: "What does service.py do?",
    });
    expect(link).toHaveAttribute(
      "href",
      "/repos/3/chat?q=What%20does%20service.py%20do%3F",
    );
    expect(
      screen.getByRole("link", { name: "What does this repository do?" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Which files change most often?" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByText("Chat opens once embedding finishes."),
    ).not.toBeInTheDocument();
  });

  it("shows the index status checklist as done", async () => {
    renderOverview();
    const section = (await screen.findByText("Index status")).closest(
      "section",
    ) as HTMLElement;
    await within(section).findByText("Summary written");
    expect(
      within(section)
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual([
      "✓Done: Downloaded and filtered",
      "✓Done: Parsed into 31 chunks",
      "✓Done: Embedded",
      "✓Done: Summary written",
    ]);
  });

  it("shows a dash for commits when the analysis has none yet", async () => {
    getAnalysis.mockResolvedValue(analysis(null));
    renderOverview();
    await screen.findByText(/A small order-pricing service\./);
    await vi.waitFor(() => expect(getAnalysis).toHaveBeenCalled());
    expect(countOf("Commits")).toHaveTextContent("\u2013");
    expect(screen.queryByText(/last \d+ weeks/)).not.toBeInTheDocument();
  });

  it("still works when the analysis request fails", async () => {
    getAnalysis.mockRejectedValue(
      new ApiError({ status: 503, code: "x", message: "down" }),
    );
    renderOverview();
    expect(
      await screen.findByText(/A small order-pricing service\./),
    ).toBeInTheDocument();
    await vi.waitFor(() => expect(getAnalysis).toHaveBeenCalled());
    expect(countOf("Commits")).toHaveTextContent("\u2013");
  });
});

describe("Overview, summary not ready", () => {
  it("says it arrives after indexing while the repository is still being processed", async () => {
    getSummary.mockResolvedValue({ repo_id: 3, status: "missing" });
    const { container } = renderOverview(
      makeRepo({
        id: 3,
        status: "ready",
        job: { stage: "embedding", progress: 50 },
        chunk_count: 20,
      }),
    );
    expect(
      await screen.findByText(/The summary is written once indexing finishes/),
    ).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(await axeViolations(container)).toEqual([]);
  });

  it("offers a retry through the analysis when a finished repository has no summary", async () => {
    getSummary.mockResolvedValue({
      repo_id: 3,
      status: "missing",
      stack: summary.stack,
      run_steps: summary.run_steps,
    });
    renderOverview();
    expect(
      await screen.findByText(/A summary could not be written/),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Open the analysis" }),
    ).toHaveAttribute("href", "/repos/3/analysis");
    // The facts that do exist are still shown.
    expect(
      screen.getByText("Python · TypeScript · pytest · pip"),
    ).toBeInTheDocument();
    expect(screen.getByText(/pip install/)).toBeInTheDocument();
  });

  it("shows empty-state text for a stack and run steps that were not found", async () => {
    getSummary.mockResolvedValue({ repo_id: 3, status: "missing" });
    renderOverview();
    expect(
      await screen.findByText("No languages or tools were detected."),
    ).toBeInTheDocument();
    expect(screen.getByText(/No run commands were found/)).toBeInTheDocument();
  });

  it("shows a loading status, then an error when the summary cannot be loaded", async () => {
    getSummary.mockReturnValue(new Promise(() => undefined));
    renderOverview();
    expect(await screen.findByRole("status")).toHaveTextContent(
      "Loading the summary",
    );
  });

  it("shows an error for a failed summary request", async () => {
    getSummary.mockRejectedValue(
      new ApiError({ status: 500, code: "x", message: "Something broke." }),
    );
    renderOverview();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Could not load the summary",
    );
  });
});

describe("Overview, still indexing", () => {
  it("does not ask for key files or commits before the code is parsed", async () => {
    getSummary.mockResolvedValue({ repo_id: 3, status: "missing" });
    renderOverview(
      makeRepo({
        id: 3,
        status: "indexing",
        job: { stage: "parsing", progress: 20 },
        chunk_count: 0,
        file_count: 0,
      }),
    );
    expect(
      await screen.findByText("Key files appear once the code is parsed."),
    ).toBeInTheDocument();
    expect(getArchitecture).not.toHaveBeenCalled();
    expect(getAnalysis).not.toHaveBeenCalled();
    expect(
      screen.getByText("Chat opens once embedding finishes."),
    ).toBeInTheDocument();
    const section = screen
      .getByText("Index status")
      .closest("section") as HTMLElement;
    expect(within(section).getByText("Parsed into chunks")).toBeInTheDocument();
  });

  it("explains a repository that failed before parsing, instead of a checklist", async () => {
    getSummary.mockResolvedValue({ repo_id: 3, status: "missing" });
    renderOverview(
      makeRepo({
        id: 3,
        status: "failed",
        job: { stage: "failed", error: "x" },
        chunk_count: 0,
      }),
    );
    expect(
      await screen.findByText("Indexing stopped before the code was parsed."),
    ).toBeInTheDocument();
  });

  it("says a too-large repository was not indexed", async () => {
    getSummary.mockResolvedValue({ repo_id: 3, status: "missing" });
    renderOverview(
      makeRepo({
        id: 3,
        status: "failed",
        job: { stage: "failed", too_large: true, error_code: "repo_too_large" },
        chunk_count: 0,
      }),
    );
    expect(
      await screen.findByText(
        "This repository was not indexed because it is too large.",
      ),
    ).toBeInTheDocument();
  });
});
