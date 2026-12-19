import type { Analysis } from "@/lib/api/types";

/** A full analysis like the mockup's, for tests. Override any part. */
export function makeAnalysis(over: Partial<Analysis> = {}): Analysis {
  const weekly = Array.from({ length: 12 }, (_, i) => ({
    week_start: `2026-0${1 + Math.floor(i / 4)}-${String(1 + (i % 4) * 7).padStart(2, "0")}`,
    commits: [1, 3, 2, 5, 6, 4, 7, 8, 5, 7, 9, 6][i],
  }));
  return {
    repo_id: 3,
    run: {
      state: "done",
      started_at: "2026-03-01T10:00:00Z",
      finished_at: "2026-03-01T10:00:40Z",
    },
    commit_insights: {
      window_weeks: 12,
      weekly,
      total_commits: 120,
      last_activity: "2026-03-01T09:00:00Z",
      folders: [],
      file_churn: {},
      churn_window_days: 90,
      sampled_commits: 100,
      partial: true,
    },
    complexity: {
      thresholds: { function_ccn: 15, file_lines: 800 },
      files_total: 14,
      files_measured: 14,
      max_ccn: 23,
      average_max_ccn: 9,
      flagged_total: 2,
      flagged: [
        {
          path: "app/service.py",
          loc: 900,
          max_ccn: 23,
          reasons: ["complex_function", "large_file"],
        },
      ],
    },
    hotspots: {
      churn_window_days: 90,
      churn_available: true,
      sampled_commits: 100,
      partial: true,
      hotspots: [
        {
          path: "app/service.py",
          churn: 5,
          max_ccn: 23,
          churn_norm: 1,
          complexity_norm: 1,
          score: 1,
        },
        {
          path: "web/format.ts",
          churn: 4,
          max_ccn: 17,
          churn_norm: 0.8,
          complexity_norm: 0.7,
          score: 0.62,
        },
      ],
    },
    risk: {
      dependencies: [
        {
          name: "requests",
          ecosystem: "pypi",
          manifest: "pyproject.toml",
          spec: "==2.0.0",
          declared: "2.0.0",
          latest: "4.1.0",
          status: "outdated",
          majors_behind: 2,
        },
        {
          name: "flask",
          ecosystem: "pypi",
          manifest: "pyproject.toml",
          spec: ">=1",
          declared: null,
          latest: "3.0.0",
          status: "unpinned",
          majors_behind: null,
        },
      ],
      dependencies_total: 2,
      outdated_total: 1,
      untested_folders: [{ folder: "web", source_files: 4, loc: 300 }],
      untested_total: 1,
      secrets: [{ path: "app/config.py", line: 7, type: "generic_secret" }],
      secrets_total: 1,
    },
    updated_at: {
      commit_insights: "2026-03-01T10:00:00Z",
      risk: "2026-03-01T10:00:30Z",
    },
    notes: {
      "hotspot:app/service.py": "Pricing logic lives here.",
      "untested:web": "The UI has no test files.",
    },
    ...over,
  };
}
