import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AnalysisView } from "@/components/analysis/analysis-view";
import { RepoProvider } from "@/components/repos/repo-context";
import { ApiError } from "@/lib/api/error";
import { api } from "@/lib/api/endpoints";
import { axeViolations } from "../helpers/axe";
import { makeAnalysis } from "../helpers/analysis";
import { makeRepo, renderWithClient } from "../helpers/render";

vi.mock("@/lib/api/endpoints", async (original) => {
  const real = await original<typeof import("@/lib/api/endpoints")>();
  return {
    ...real,
    api: { ...real.api, getAnalysis: vi.fn(), runAnalysis: vi.fn() },
  };
});
const getAnalysis = vi.mocked(api.getAnalysis);
const runAnalysis = vi.mocked(api.runAnalysis);

function view() {
  return renderWithClient(
    <RepoProvider
      value={{ repo: makeRepo({ id: 3 }), mode: "static" as never }}
    >
      <AnalysisView />
    </RepoProvider>,
  );
}
const EMPTY = {
  commit_insights: null,
  complexity: null,
  hotspots: null,
  risk: null,
  updated_at: {},
  notes: {},
  run: null,
};

beforeEach(() => {
  getAnalysis.mockReset().mockResolvedValue(makeAnalysis());
  runAnalysis.mockReset();
});
afterEach(() => vi.useRealTimers());

describe("AnalysisView, results", () => {
  it("shows the four numbers, the partial-history note and no axe violations", async () => {
    const { container } = view();
    expect(
      await screen.findByText(
        "Based on the newest 100 commits, so history is partial. Metrics are computed; the AI only explains them.",
      ),
    ).toBeInTheDocument();
    for (const [label, value] of [
      ["Files", "14"],
      ["Hotspots ranked", "2"],
      ["Risks found", "3"],
      ["Commits analyzed", "100"],
    ]) {
      expect(screen.getByText(label).previousElementSibling).toHaveTextContent(
        value,
      );
    }
    expect(await axeViolations(container)).toEqual([]);
  });

  it("says nothing about partial history when the API does not", async () => {
    const a = makeAnalysis();
    a.commit_insights = { ...a.commit_insights!, partial: false };
    getAnalysis.mockResolvedValue(a);
    view();
    expect(
      await screen.findByText(
        "Metrics are computed; the AI only explains them.",
      ),
    ).toBeInTheDocument();
  });

  it("ranks hotspots with their scores, a link to each file and the model's note", async () => {
    view();
    const table = await screen.findByRole("table", {
      name: "Tech debt hotspots",
    });
    const first = within(table).getAllByRole("row")[1];
    expect(first).toHaveTextContent("app/service.py");
    expect(first).toHaveTextContent("1.00");
    expect(first).toHaveTextContent("Pricing logic lives here.");
    expect(
      within(first).getByRole("link", { name: "app/service.py" }),
    ).toHaveAttribute("href", "/repos/3/files?path=app%2Fservice.py");
    expect(within(table).getAllByRole("row")[2]).toHaveTextContent("0.62");
  });

  it("shows dashes when change history was not available", async () => {
    const a = makeAnalysis();
    a.hotspots = { ...a.hotspots!, churn_available: false };
    getAnalysis.mockResolvedValue(a);
    view();
    expect(
      await screen.findByText(/Change history was not available/),
    ).toBeInTheDocument();
  });

  it("lists risks worst first with severity in words, and never a secret's value", async () => {
    view();
    const risks = (
      await screen.findByRole("heading", { name: "Risks" })
    ).closest("section")!;
    const items = within(risks).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("High: Secret-looking string");
    expect(items[0]).toHaveTextContent("app/config.py line 7");
    expect(items[0]).toHaveTextContent("The value is never shown");
    expect(
      within(items[0]).getByRole("link", { name: "View line" }),
    ).toHaveAttribute("href", "/repos/3/files?path=app%2Fconfig.py#L7");
    expect(items[1]).toHaveTextContent("Medium: Outdated dependency: requests");
    expect(items[2]).toHaveTextContent("web/ has no tests");
    expect(items[2]).toHaveTextContent("The UI has no test files.");
    expect(
      within(risks).getByText(/1 dependency allows any newer version/),
    ).toBeInTheDocument();
  });

  it("says when there are no risks", async () => {
    const a = makeAnalysis();
    a.risk = {
      ...a.risk!,
      secrets: [],
      secrets_total: 0,
      dependencies: [],
      outdated_total: 0,
      untested_folders: [],
      untested_total: 0,
    };
    getAnalysis.mockResolvedValue(a);
    view();
    expect(await screen.findByText(/No risks were found/)).toBeInTheDocument();
  });

  it("draws commits per week with a text summary and a table of numbers", async () => {
    view();
    const chart = await screen.findByRole("img", {
      name: /Commits per week over 12 weeks\. The busiest week, starting .*, had 9\. The latest week had 6\./,
    });
    expect(chart.querySelectorAll("rect")).toHaveLength(12);
    expect(screen.getByText("12 weeks ago")).toBeInTheDocument();
    expect(screen.getByText("This week")).toBeInTheDocument();
    expect(
      screen.getByRole("table", { name: "Commits per week", hidden: true }),
    ).toBeInTheDocument();
  });

  it("lists flagged files with the reasons", async () => {
    view();
    const table = await screen.findByRole("table", {
      name: "Large or complex files",
    });
    expect(table).toHaveTextContent("complex function, large file");
    expect(
      screen.getByText(
        /Flagged when a function's complexity is over 15 or a file has more than 800 lines/,
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Showing 1 of 2 flagged files."),
    ).toBeInTheDocument();
  });

  it("marks parts that are not computed yet, instead of showing zeros", async () => {
    getAnalysis.mockResolvedValue(makeAnalysis({ hotspots: null, risk: null }));
    view();
    expect(
      await screen.findByText("Hotspots have not been computed yet."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Risks have not been computed yet."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Hotspots ranked").previousElementSibling,
    ).toHaveTextContent("–");
  });
});

describe("AnalysisView, states", () => {
  it("shows loading, then an error with retry", async () => {
    getAnalysis.mockRejectedValueOnce(
      new ApiError({ status: 500, code: "internal_error", message: "Down." }),
    );
    view();
    expect(screen.getByText("Loading the analysis")).toBeInTheDocument();
    expect(
      await screen.findByText("Could not load the analysis"),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(
      await screen.findByRole("table", { name: "Tech debt hotspots" }),
    ).toBeInTheDocument();
  });

  it("offers to run the analysis when there are no results", async () => {
    getAnalysis.mockResolvedValue(makeAnalysis(EMPTY));
    view();
    expect(
      await screen.findByText(/There are no results yet/),
    ).toBeInTheDocument();
    expect(screen.getByText("Not analysed yet.")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Run analysis" }),
    ).toBeInTheDocument();
  });

  it("explains a partial run and a failed run", async () => {
    getAnalysis.mockResolvedValue(
      makeAnalysis({
        run: {
          state: "partial",
          started_at: "2026-03-01T10:00:00Z",
          error_code: "github_rate_limited",
        },
      }),
    );
    const first = view();
    expect(
      await screen.findByText("Some parts could not be computed"),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/rate limit stopped part of the history/),
    ).toBeInTheDocument();
    first.unmount();

    getAnalysis.mockResolvedValue(
      makeAnalysis({
        run: {
          state: "failed",
          started_at: "2026-03-01T10:00:00Z",
          error_code: null,
        },
      }),
    );
    view();
    expect(
      await screen.findByText("The last analysis failed"),
    ).toBeInTheDocument();
  });
});

describe("AnalysisView, re-run", () => {
  it("starts a run, shows it running, polls, and shows the new results", async () => {
    runAnalysis.mockResolvedValue({
      repo_id: 3,
      run: { state: "running", started_at: new Date().toISOString() },
    });
    view();
    await screen.findByRole("table", { name: "Tech debt hotspots" });

    getAnalysis.mockResolvedValue(
      makeAnalysis({
        run: { state: "running", started_at: new Date().toISOString() },
      }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Re-run analysis" }),
    );
    expect(runAnalysis).toHaveBeenCalledExactlyOnceWith(3);
    expect(await screen.findByText("Analysis is running")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Analysis running…" }),
    ).toBeInTheDocument();

    getAnalysis.mockResolvedValue(
      makeAnalysis({
        run: { state: "done", started_at: new Date().toISOString() },
      }),
    );
    await waitFor(
      () =>
        expect(
          screen.queryByText("Analysis is running"),
        ).not.toBeInTheDocument(),
      { timeout: 6000 },
    );
    expect(
      screen.getByRole("button", { name: "Re-run analysis" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Analysis finished.")).toBeInTheDocument();
  }, 10000);

  it.each([
    [409, /already be running/],
    [429, /Try again in 60 seconds/],
    [503, /queue is not available/],
  ])("explains a %i", async (status, message) => {
    runAnalysis.mockRejectedValue(
      new ApiError({
        status,
        code: "x",
        message: "raw",
        retryAfterSeconds: status === 429 ? 60 : undefined,
      }),
    );
    view();
    await userEvent.click(
      await screen.findByRole("button", { name: "Re-run analysis" }),
    );
    expect(
      await screen.findByText("Could not start the analysis"),
    ).toBeInTheDocument();
    expect(screen.getByText(message)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Re-run analysis" }),
    ).toBeInTheDocument();
  });

  it("stops refreshing a run that has gone on too long, and says so", async () => {
    getAnalysis.mockResolvedValue(
      makeAnalysis({
        run: { state: "running", started_at: "2020-01-01T00:00:00Z" },
      }),
    );
    view();
    expect(
      await screen.findByText("The analysis is taking longer than usual"),
    ).toBeInTheDocument();
    expect(screen.queryByText("Analysis is running")).not.toBeInTheDocument();
    await act(async () => new Promise((r) => setTimeout(r, 50)));
    expect(getAnalysis).toHaveBeenCalledTimes(1);
  });
});
