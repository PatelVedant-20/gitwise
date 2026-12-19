import { describe, expect, it } from "vitest";
import {
  CHART_HEIGHT,
  hiddenCounts,
  isEmptyAnalysis,
  lastUpdated,
  pollInterval,
  rerunErrorMessage,
  riskItems,
  runReason,
  runStalled,
  summaryStats,
  unpinnedCount,
  weeklyBars,
} from "@/lib/analysis/derive";
import { ApiError } from "@/lib/api/error";
import { makeAnalysis } from "../helpers/analysis";

describe("riskItems", () => {
  const items = riskItems(makeAnalysis(), 3);
  it("lists secrets first, then outdated dependencies, then untested folders", () => {
    expect(items.map((i) => i.id.split(":")[0])).toEqual([
      "secret",
      "dep",
      "untested",
    ]);
    expect(items[0].tone).toBe("bad");
    expect(items[1].tone).toBe("warn");
  });
  it("never shows a secret's value, and links to its line", () => {
    expect(items[0].detail).toBe(
      "app/config.py line 7 matches a generic secret pattern. The value is never shown or sent to the AI.",
    );
    expect(items[0].href).toBe("/repos/3/files?path=app%2Fconfig.py#L7");
    expect(items[0].note).toBeUndefined();
  });
  it("describes an outdated dependency, linking its manifest", () => {
    expect(items[1].title).toBe("Outdated dependency: requests");
    expect(items[1].detail).toBe(
      "requests ==2.0.0, latest is 4.1.0 (2 major versions behind). Declared in pyproject.toml.",
    );
    expect(items[1].href).toBe("/repos/3/files?path=pyproject.toml");
  });
  it("carries a model note when there is one", () => {
    expect(items[2].title).toBe("web/ has no tests");
    expect(items[2].note).toBe("The UI has no test files.");
    expect(items[2].detail).toBe(
      "No test files match 4 source files (300 lines).",
    );
  });
  it("words top-level files, and returns nothing without a risk report", () => {
    const root = riskItems(
      makeAnalysis({
        risk: {
          ...makeAnalysis().risk!,
          secrets: [],
          dependencies: [],
          untested_folders: [{ folder: "(root)", source_files: 1, loc: 9 }],
        },
      }),
      3,
    );
    expect(root[0].title).toBe("Top-level files have no tests");
    expect(root[0].detail).toBe("No test files match 1 source file (9 lines).");
    expect(riskItems(makeAnalysis({ risk: null }), 3)).toEqual([]);
  });
});

describe("counts and stats", () => {
  it("counts unpinned separately and reports findings that are not listed", () => {
    expect(unpinnedCount(makeAnalysis())).toBe(1);
    const a = makeAnalysis();
    a.risk = {
      ...a.risk!,
      outdated_total: 9,
      untested_total: 4,
      secrets_total: 1,
    };
    expect(hiddenCounts(a)).toEqual({
      dependencies: 8,
      untested: 3,
      secrets: 0,
    });
    expect(hiddenCounts(makeAnalysis({ risk: null }))).toEqual({
      dependencies: 0,
      untested: 0,
      secrets: 0,
    });
  });
  it("gives the four numbers, and null for a part not computed", () => {
    expect(summaryStats(makeAnalysis())).toEqual([
      { label: "Files", value: "14" },
      { label: "Hotspots ranked", value: "2" },
      { label: "Risks found", value: "3" },
      { label: "Commits analyzed", value: "100" },
    ]);
    expect(
      summaryStats(makeAnalysis({ risk: null, hotspots: null })).map(
        (s) => s.value,
      ),
    ).toEqual(["14", null, null, "100"]);
  });
  it("knows an empty analysis and its last update", () => {
    expect(
      isEmptyAnalysis(
        makeAnalysis({
          commit_insights: null,
          complexity: null,
          hotspots: null,
          risk: null,
        }),
      ),
    ).toBe(true);
    expect(isEmptyAnalysis(makeAnalysis())).toBe(false);
    expect(lastUpdated(makeAnalysis())).toBe("2026-03-01T10:00:30Z");
    expect(lastUpdated(makeAnalysis({ updated_at: {} }))).toBeNull();
  });
});

describe("polling", () => {
  const running = (startedAt: string) =>
    makeAnalysis({ run: { state: "running", started_at: startedAt } });
  const now = Date.parse("2026-03-01T10:05:00Z");
  it("polls every few seconds while running, and not otherwise", () => {
    expect(pollInterval(running("2026-03-01T10:04:30Z"), now)).toBe(3000);
    expect(pollInterval(makeAnalysis(), now)).toBe(false);
    expect(pollInterval(undefined, now)).toBe(false);
    expect(pollInterval(makeAnalysis({ run: null }), now)).toBe(false);
  });
  it("gives up after ten minutes", () => {
    expect(pollInterval(running("2026-03-01T09:50:00Z"), now)).toBe(false);
    expect(runStalled(running("2026-03-01T09:50:00Z"), now)).toBe(true);
    expect(runStalled(running("2026-03-01T10:04:00Z"), now)).toBe(false);
  });
});

describe("messages", () => {
  it("explains run errors in plain words", () => {
    expect(runReason("github_rate_limited")).toMatch(/rate limit/);
    expect(runReason("weird_code")).toBe(
      "Part of the analysis could not be computed.",
    );
    expect(runReason(null)).toBe("");
  });
  it("explains refused re-runs", () => {
    const err = (status: number, retryAfterSeconds?: number) =>
      new ApiError({ status, code: "x", message: "RAW", retryAfterSeconds });
    expect(rerunErrorMessage(err(409))).toMatch(/already be running/);
    expect(rerunErrorMessage(err(429, 120))).toMatch(/Try again in 2 minutes/);
    expect(rerunErrorMessage(err(429))).toMatch(/Try again later/);
    expect(rerunErrorMessage(err(503))).toMatch(/queue is not available/);
    expect(rerunErrorMessage(err(0))).toMatch(/Could not reach/);
    expect(rerunErrorMessage(err(404))).toMatch(/could not be found/);
    expect(rerunErrorMessage(err(500))).not.toContain("RAW");
    expect(rerunErrorMessage(new Error("x"))).toMatch(/Something went wrong/);
  });
});

describe("weeklyBars", () => {
  it("scales to the busiest week, marks the latest, and keeps a tiny week visible", () => {
    const bars = weeklyBars(
      [
        { week_start: "2026-01-05", commits: 0 },
        { week_start: "2026-01-12", commits: 1 },
        { week_start: "2026-01-19", commits: 100 },
        { week_start: "2026-01-26", commits: 50 },
      ],
      300,
    );
    expect(bars.map((b) => b.height)).toEqual([
      0,
      3,
      CHART_HEIGHT,
      CHART_HEIGHT / 2,
    ]);
    expect(bars.map((b) => b.latest)).toEqual([false, false, false, true]);
    expect(bars[3].label).toBe("50 commits, week of 2026-01-26");
    expect(bars[1].label).toBe("1 commit, week of 2026-01-12");
    for (const b of bars) expect(b.x + b.width).toBeLessThanOrEqual(300.0001);
  });
  it("handles no weeks and all-zero weeks", () => {
    expect(weeklyBars([], 300)).toEqual([]);
    expect(
      weeklyBars([{ week_start: "2026-01-05", commits: 0 }], 300)[0].height,
    ).toBe(0);
  });
});
