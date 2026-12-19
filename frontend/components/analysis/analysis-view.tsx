"use client";

import { useRepoContext } from "@/components/repos/repo-context";
import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { LoadingRegion, Skeleton } from "@/components/ui/skeleton";
import {
  hiddenCounts,
  isEmptyAnalysis,
  lastUpdated,
  rerunErrorMessage,
  riskItems,
  runReason,
  runStalled,
  summaryStats,
  unpinnedCount,
} from "@/lib/analysis/derive";
import { useAnalysisPage, useRerun } from "@/lib/analysis/queries";
import { describeError } from "@/lib/api/error";
import type { Analysis } from "@/lib/api/types";
import { timeAgo } from "@/lib/format";
import { FlaggedFiles, Hotspots, NotComputed } from "./hotspots";
import { RisksList } from "./risks-list";
import { WeeklyChart } from "./weekly-chart";

function Section({
  title,
  hint,
  children,
}: {
  title: string;
  hint?: string;
  children: React.ReactNode;
}) {
  return (
    <section className="min-w-0">
      <h3 className="font-heading text-section">{title}</h3>
      {hint ? <p className="mt-1 text-muted">{hint}</p> : null}
      <div className="mt-4">{children}</div>
    </section>
  );
}

export function AnalysisView() {
  const { repo } = useRepoContext();
  const query = useAnalysisPage(repo.id);
  const rerun = useRerun(repo.id);

  if (query.isPending) {
    return (
      <LoadingRegion label="Loading the analysis">
        <Skeleton className="h-24 w-full" />
        <Skeleton className="mt-8 h-64 w-full" />
      </LoadingRegion>
    );
  }
  if (query.isError) {
    return (
      <Notice tone="bad" title="Could not load the analysis">
        <p>{describeError(query.error)}</p>
        <Button
          variant="secondary"
          className="mt-3"
          pending={query.isFetching}
          pendingLabel="Retrying…"
          onClick={() => void query.refetch()}
        >
          Try again
        </Button>
      </Notice>
    );
  }

  const analysis = query.data;
  const running = analysis.run?.state === "running" && !runStalled(analysis);
  const updated = lastUpdated(analysis);

  const runButton = (
    <Button
      variant="secondary"
      pending={rerun.isPending || running}
      pendingLabel={running ? "Analysis running…" : "Starting…"}
      onClick={() => rerun.mutate()}
    >
      {isEmptyAnalysis(analysis) ? "Run analysis" : "Re-run analysis"}
    </Button>
  );

  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-4">
        <p className="text-sm text-muted">
          {updated ? `Updated ${timeAgo(updated)}.` : "Not analysed yet."}
        </p>
        {runButton}
      </div>

      <div className="mt-4 space-y-3">
        <RunNotices analysis={analysis} running={running} />
        {rerun.isError ? (
          <Notice tone="bad" title="Could not start the analysis">
            {rerunErrorMessage(rerun.error)}
          </Notice>
        ) : null}
      </div>

      {isEmptyAnalysis(analysis) ? (
        <p className="mt-10 max-w-xl text-muted">
          {running
            ? "The analysis is running. The results appear here as each part finishes."
            : "There are no results yet. Run the analysis to see hotspots, risks and commit history."}
        </p>
      ) : (
        <Results analysis={analysis} repoId={repo.id} />
      )}
    </div>
  );
}

function RunNotices({
  analysis,
  running,
}: {
  analysis: Analysis;
  running: boolean;
}) {
  const run = analysis.run;
  if (!run) return null;
  const reason = runReason(run.error_code);
  return (
    <>
      <p role="status" className="sr-only">
        {running
          ? "Analysis is running."
          : run.state === "done"
            ? "Analysis finished."
            : ""}
      </p>
      {running ? (
        <Notice tone="info" title="Analysis is running">
          This page refreshes by itself. It usually takes under a minute.
        </Notice>
      ) : null}
      {run.state === "running" && !running ? (
        <Notice tone="warn" title="The analysis is taking longer than usual">
          Refreshing has stopped. Reload the page in a few minutes to check
          again.
        </Notice>
      ) : null}
      {run.state === "partial" ? (
        <Notice tone="warn" title="Some parts could not be computed">
          {reason || "Part of the analysis could not be computed."} The parts
          below that are marked as not computed will fill in after a re-run.
        </Notice>
      ) : null}
      {run.state === "failed" ? (
        <Notice tone="bad" title="The last analysis failed">
          {reason || "The analysis could not be completed."} You can run it
          again.
        </Notice>
      ) : null}
    </>
  );
}

function Results({ analysis, repoId }: { analysis: Analysis; repoId: number }) {
  const stats = summaryStats(analysis);
  const insights = analysis.commit_insights;
  const items = riskItems(analysis, repoId);
  const hidden = hiddenCounts(analysis);
  const hiddenTotal = hidden.dependencies + hidden.untested + hidden.secrets;

  return (
    <div className="mt-8">
      <dl className="grid grid-cols-2 border-t border-ink lg:grid-cols-4">
        {stats.map((stat) => (
          <div
            key={stat.label}
            className="border-b border-rule px-4 py-5 lg:border-b-0 lg:border-l lg:first:border-l-0"
          >
            <dd className="font-heading text-title leading-none">
              {stat.value ?? "–"}
            </dd>
            <dt className="mt-2 text-muted">
              {stat.label}
              {stat.value === null ? (
                <span className="sr-only">: not computed yet</span>
              ) : null}
            </dt>
          </div>
        ))}
      </dl>
      <p className="mt-4 text-sm text-muted">
        {insights?.partial
          ? `Based on the newest ${insights.sampled_commits.toLocaleString("en")} commits, so history is partial. `
          : ""}
        Metrics are computed; the AI only explains them.
      </p>

      <div className="mt-10 grid grid-cols-1 gap-12 lg:grid-cols-[minmax(0,1fr)_22rem]">
        <div className="min-w-0 space-y-12">
          <Section
            title="Tech debt hotspots"
            hint="Files that change often and are complex"
          >
            <Hotspots analysis={analysis} repoId={repoId} />
          </Section>
          <Section title="Large or complex files">
            <FlaggedFiles analysis={analysis} repoId={repoId} />
          </Section>
          <Section title="Commits per week">
            {insights ? (
              <WeeklyChart
                weekly={insights.weekly}
                windowWeeks={insights.window_weeks}
              />
            ) : (
              <NotComputed what="Commit history has" />
            )}
          </Section>
        </div>
        <div className="min-w-0">
          <Section title="Risks">
            {analysis.risk ? (
              <RisksList
                items={items}
                unpinned={unpinnedCount(analysis)}
                hidden={hiddenTotal}
              />
            ) : (
              <NotComputed what="Risks have" />
            )}
          </Section>
        </div>
      </div>
    </div>
  );
}
