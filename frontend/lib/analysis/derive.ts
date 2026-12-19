import type { Analysis } from "@/lib/api/types";
import { ApiError } from "@/lib/api/error";
import { formatWait } from "@/lib/format";
import { filePageHref } from "@/lib/files/hash";

export type RiskTone = "warn" | "bad" | "neutral";
export type RiskItem = {
  id: string;
  tone: RiskTone;
  title: string;
  detail: string;
  /** A one-sentence note written by a model, when there is one. */
  note?: string;
  href?: string;
  linkLabel?: string;
};

const plural = (n: number, one: string, many = `${one}s`) =>
  `${n} ${n === 1 ? one : many}`;

/**
 * The risks to show, worst first: secret-looking strings, outdated dependencies, then folders
 * with no tests. Unpinned ranges are one summary line, since they are common and low-risk.
 * Nothing here ever includes a secret's value; the API never sends one.
 */
export function riskItems(analysis: Analysis, repoId: number): RiskItem[] {
  const report = analysis.risk;
  if (!report) return [];
  const notes = analysis.notes ?? {};
  const items: RiskItem[] = [];

  for (const s of report.secrets) {
    items.push({
      id: `secret:${s.path}:${s.line}`,
      tone: "bad",
      title: "Secret-looking string",
      detail: `${s.path} line ${s.line} matches a ${s.type.replace(/_/g, " ")} pattern. The value is never shown or sent to the AI.`,
      href: `${filePageHref(repoId, s.path)}#L${s.line}`,
      linkLabel: "View line",
    });
  }
  for (const d of report.dependencies.filter((x) => x.status === "outdated")) {
    const behind = d.majors_behind;
    items.push({
      id: `dep:${d.manifest}:${d.name}`,
      tone: "warn",
      title: `Outdated dependency: ${d.name}`,
      detail:
        `${d.name} ${d.spec}${d.latest ? `, latest is ${d.latest}` : ""}` +
        `${behind ? ` (${plural(behind, "major version")} behind)` : ""}. Declared in ${d.manifest}.`,
      note: notes[`dependency:${d.manifest}:${d.name}`],
      href: filePageHref(repoId, d.manifest),
      linkLabel: "View manifest",
    });
  }
  for (const f of report.untested_folders) {
    items.push({
      id: `untested:${f.folder}`,
      tone: "warn",
      title: `${f.folder === "(root)" ? "Top-level files have" : `${f.folder}/ has`} no tests`,
      detail: `No test files match ${plural(f.source_files, "source file")} (${f.loc.toLocaleString("en")} lines).`,
      note: notes[`untested:${f.folder}`],
    });
  }
  return items;
}

/** How many findings the lists leave out, so the page can say "showing N of M". */
export function hiddenCounts(analysis: Analysis): {
  dependencies: number;
  untested: number;
  secrets: number;
} {
  const risk = analysis.risk;
  if (!risk) return { dependencies: 0, untested: 0, secrets: 0 };
  const shownOutdated = risk.dependencies.filter(
    (d) => d.status === "outdated",
  ).length;
  return {
    dependencies: Math.max(0, risk.outdated_total - shownOutdated),
    untested: Math.max(0, risk.untested_total - risk.untested_folders.length),
    secrets: Math.max(0, risk.secrets_total - risk.secrets.length),
  };
}

/** Dependencies that allow any newer version. One line on the page, not a risk each. */
export function unpinnedCount(analysis: Analysis): number {
  return (
    analysis.risk?.dependencies.filter((d) => d.status === "unpinned").length ??
    0
  );
}

export type Stat = { label: string; value: string | null };

/** The four numbers at the top. A number is null when its part has not been computed. */
export function summaryStats(analysis: Analysis): Stat[] {
  const risk = analysis.risk;
  const insights = analysis.commit_insights;
  const fmt = (n: number) => n.toLocaleString("en");
  return [
    {
      label: "Files",
      value: analysis.complexity ? fmt(analysis.complexity.files_total) : null,
    },
    {
      label: "Hotspots ranked",
      value: analysis.hotspots ? fmt(analysis.hotspots.hotspots.length) : null,
    },
    {
      label: "Risks found",
      value: risk
        ? fmt(risk.outdated_total + risk.untested_total + risk.secrets_total)
        : null,
    },
    {
      label: "Commits analyzed",
      value: insights
        ? fmt(insights.sampled_commits || insights.total_commits)
        : null,
    },
  ];
}

export function isEmptyAnalysis(analysis: Analysis): boolean {
  return (
    !analysis.commit_insights &&
    !analysis.complexity &&
    !analysis.hotspots &&
    !analysis.risk
  );
}

/** The latest time any part was computed. */
export function lastUpdated(analysis: Analysis): string | null {
  const times = Object.values(analysis.updated_at).filter(
    (t) => !Number.isNaN(Date.parse(t)),
  );
  if (times.length === 0) return null;
  return times.reduce((a, b) => (Date.parse(a) > Date.parse(b) ? a : b));
}

export const POLL_MS = 3000;
export const POLL_LIMIT_MS = 10 * 60_000;

/** How long to wait before asking again, or false to stop: not running, or running too long. */
export function pollInterval(
  analysis: Analysis | undefined,
  now: number = Date.now(),
): number | false {
  const run = analysis?.run;
  if (run?.state !== "running") return false;
  return now - Date.parse(run.started_at) > POLL_LIMIT_MS ? false : POLL_MS;
}

export function runStalled(
  analysis: Analysis,
  now: number = Date.now(),
): boolean {
  const run = analysis.run;
  return (
    run?.state === "running" && now - Date.parse(run.started_at) > POLL_LIMIT_MS
  );
}

const ERROR_CODES: Record<string, string> = {
  github_rate_limited:
    "GitHub's rate limit stopped part of the history. Try again in a while.",
  github_unavailable: "GitHub could not be reached for the commit history.",
  repo_not_found: "The repository can no longer be found on GitHub.",
  registry_unavailable:
    "The package registries could not be reached, so some dependency checks are missing.",
};

/** A reason for a partial or failed run, in plain words. */
export function runReason(code: string | null | undefined): string {
  if (!code) return "";
  return ERROR_CODES[code] ?? "Part of the analysis could not be computed.";
}

/** Why a re-run request was refused, in plain words. */
export function rerunErrorMessage(error: unknown): string {
  if (!(error instanceof ApiError)) return "Something went wrong. Try again.";
  switch (error.status) {
    case 0:
      return "Could not reach GitWise. Check your connection and try again.";
    case 404:
      return "This repository could not be found.";
    case 409:
      return "The analysis cannot be re-run right now. It may already be running, or the repository is still being indexed.";
    case 429:
      return error.retryAfterSeconds
        ? `Analysis can be re-run a few times an hour. Try again in ${formatWait(error.retryAfterSeconds)}.`
        : "Analysis can be re-run a few times an hour. Try again later.";
    case 503:
      return "The analysis queue is not available right now. Try again in a minute.";
    default:
      return "The analysis could not be started. Try again.";
  }
}

export type Bar = {
  x: number;
  y: number;
  width: number;
  height: number;
  label: string;
  latest: boolean;
};

export const CHART_HEIGHT = 160;
const GAP = 6;

/** Bars for the weekly chart. The tallest week fills the height; a week with commits is never invisible. */
export function weeklyBars(
  weekly: readonly { week_start: string; commits: number }[],
  width: number,
): Bar[] {
  if (weekly.length === 0) return [];
  const max = Math.max(1, ...weekly.map((w) => w.commits));
  const barWidth = (width - GAP * (weekly.length - 1)) / weekly.length;
  return weekly.map((w, i) => {
    const raw = (w.commits / max) * CHART_HEIGHT;
    const height = w.commits > 0 ? Math.max(3, raw) : 0;
    return {
      x: i * (barWidth + GAP),
      y: CHART_HEIGHT - height,
      width: barWidth,
      height,
      label: `${plural(w.commits, "commit")}, week of ${w.week_start}`,
      latest: i === weekly.length - 1,
    };
  });
}
