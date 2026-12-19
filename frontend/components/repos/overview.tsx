"use client";

import Link from "next/link";
import { InlineCode } from "@/components/ui/inline-code";
import { Notice } from "@/components/ui/notice";
import { SectionLabel } from "@/components/ui/section-label";
import { LoadingRegion, Skeleton } from "@/components/ui/skeleton";
import { describeError } from "@/lib/api/error";
import type { RepoListItem, Summary } from "@/lib/api/types";
import { formatCount } from "@/lib/format";
import { availability } from "@/lib/repos/availability";
import {
  indexChecklist,
  keyFiles,
  paragraphs,
  splitInlineCode,
  stackItems,
  suggestions,
} from "@/lib/repos/overview";
import {
  useAnalysis,
  useArchitecture,
  useSummary,
} from "@/lib/repos/overview-queries";
import { repoState } from "@/lib/repos/status";
import { IndexChecklist } from "./index-checklist";
import { useRepoContext } from "./repo-context";

function WithCode({ text }: { text: string }) {
  return (
    <>
      {splitInlineCode(text).map((part, i) =>
        part.code ? (
          <InlineCode key={i}>{part.text}</InlineCode>
        ) : (
          <span key={i}>{part.text}</span>
        ),
      )}
    </>
  );
}

function SummarySection({
  repo,
  summary,
}: {
  repo: RepoListItem;
  summary: ReturnType<typeof useSummary>;
}) {
  const state = repoState(repo);
  const indexing =
    state.kind === "working" || state.kind === "waiting_for_quota";
  return (
    <section aria-labelledby="summary-heading">
      <SectionLabel as="h2">
        <span id="summary-heading">Summary</span>
      </SectionLabel>
      {summary.isPending ? (
        <LoadingRegion label="Loading the summary" className="mt-4">
          <Skeleton className="h-5 w-full max-w-xl" />
          <Skeleton className="mt-3 h-5 w-full max-w-lg" />
          <Skeleton className="mt-3 h-5 w-64" />
        </LoadingRegion>
      ) : summary.isError ? (
        <Notice tone="bad" title="Could not load the summary" className="mt-4">
          {describeError(summary.error)}
        </Notice>
      ) : summary.data.overview ? (
        <div className="mt-4 max-w-2xl space-y-4 text-xl leading-9">
          {paragraphs(summary.data.overview).map((text, i) => (
            <p key={i}>
              <WithCode text={text} />
            </p>
          ))}
        </div>
      ) : (
        <Notice tone="info" className="mt-4 max-w-2xl">
          {indexing
            ? "The summary is written once indexing finishes. The facts below are available as soon as the code is parsed."
            : "A summary could not be written for this repository yet. Re-running the analysis tries again."}
          {!indexing ? (
            <>
              {" "}
              <Link
                href={`/repos/${repo.id}/analysis`}
                className="underline underline-offset-4"
              >
                Open the analysis
              </Link>
            </>
          ) : null}
        </Notice>
      )}
    </section>
  );
}

function StackSection({ stack }: { stack: Summary["stack"] }) {
  const items = stackItems(stack);
  return (
    <section aria-labelledby="stack-heading" className="mt-12">
      <SectionLabel as="h2">
        <span id="stack-heading">Stack</span>
      </SectionLabel>
      {items.length > 0 ? (
        <p className="mt-3 font-mono text-lg">{items.join(" · ")}</p>
      ) : (
        <p className="mt-3 text-muted">No languages or tools were detected.</p>
      )}
    </section>
  );
}

function RunSection({ steps }: { steps: Summary["run_steps"] }) {
  return (
    <section aria-labelledby="run-heading" className="mt-12">
      <SectionLabel as="h2">
        <span id="run-heading">How to run</span>
      </SectionLabel>
      {steps && steps.length > 0 ? (
        <ol role="list" className="mt-3 max-w-2xl space-y-4">
          {steps.map((step) => (
            <li key={`${step.label}:${step.command}`}>
              <p className="text-sm text-muted">
                {step.label}
                {step.source ? <span> · from {step.source}</span> : null}
              </p>
              <pre
                tabIndex={0}
                aria-label={`Command: ${step.label}`}
                className="mt-1 overflow-x-auto rounded-control border border-rule bg-code px-5 py-4 font-mono text-sm"
              >
                <code>{step.command}</code>
              </pre>
            </li>
          ))}
        </ol>
      ) : (
        <p className="mt-3 text-muted">
          No run commands were found in the project files. Ask in chat how to
          start it.
        </p>
      )}
    </section>
  );
}

function KeyFilesSection({
  repo,
  architecture,
  enabled,
}: {
  repo: RepoListItem;
  architecture: ReturnType<typeof useArchitecture>;
  enabled: boolean;
}) {
  const files = keyFiles(architecture.data);
  return (
    <section aria-labelledby="files-heading" className="mt-12">
      <SectionLabel as="h2">
        <span id="files-heading">Key files</span>
      </SectionLabel>
      {!enabled ? (
        <p className="mt-3 text-muted">
          Key files appear once the code is parsed.
        </p>
      ) : architecture.isPending ? (
        <LoadingRegion label="Loading key files" className="mt-3">
          <Skeleton className="h-10 w-full max-w-2xl" />
        </LoadingRegion>
      ) : architecture.isError ? (
        <p className="mt-3 text-muted">Key files could not be loaded.</p>
      ) : files.length === 0 ? (
        <p className="mt-3 text-muted">No files stand out yet.</p>
      ) : (
        <ul role="list" className="mt-3 max-w-2xl border-t border-rule">
          {files.map((file) => (
            <li
              key={file.path}
              className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 border-b border-rule py-4"
            >
              <Link
                href={`/repos/${repo.id}/files?path=${encodeURIComponent(file.path)}`}
                className="break-all rounded-chip font-mono font-medium underline decoration-1 underline-offset-4"
              >
                {file.path}
              </Link>
              <span className="text-muted">{file.group}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Count({
  label,
  value,
  hint,
}: {
  label: string;
  value: string;
  hint?: string;
}) {
  return (
    <div className="flex items-baseline justify-between gap-4 border-b border-rule py-4">
      <dt className="text-muted">
        {label}
        {hint ? <span className="block text-sm">{hint}</span> : null}
      </dt>
      <dd className="font-heading text-3xl tabular-nums">{value}</dd>
    </div>
  );
}

export function Overview() {
  const { repo } = useRepoContext();
  const parsed = availability(repo, "files").available;
  const chat = availability(repo, "chat");

  const summary = useSummary(repo.id);
  const architecture = useArchitecture(repo.id, parsed);
  const analysis = useAnalysis(repo.id, parsed);

  const files = keyFiles(architecture.data);
  const insights = analysis.data?.commit_insights ?? null;
  const checklist = indexChecklist(repo, summary.data?.status === "ready");
  const state = repoState(repo);

  return (
    <div className="grid gap-12 lg:grid-cols-[minmax(0,1fr)_20rem] lg:gap-16">
      <div>
        <h2 className="sr-only">Overview</h2>
        <SummarySection repo={repo} summary={summary} />
        <StackSection stack={summary.data?.stack} />
        <RunSection steps={summary.data?.run_steps} />
        <KeyFilesSection
          repo={repo}
          architecture={architecture}
          enabled={parsed}
        />
      </div>

      <aside aria-label="Repository details" className="space-y-12">
        <section aria-labelledby="counts-heading">
          <SectionLabel as="h2">
            <span id="counts-heading">Repository</span>
          </SectionLabel>
          <dl className="mt-3 border-t border-rule">
            <Count
              label="Files"
              value={parsed ? formatCount(repo.file_count) : "–"}
            />
            <Count
              label="Chunks"
              value={repo.chunk_count > 0 ? formatCount(repo.chunk_count) : "–"}
            />
            <Count
              label="Commits"
              value={insights ? formatCount(insights.total_commits) : "–"}
              hint={
                insights ? `last ${insights.window_weeks} weeks` : undefined
              }
            />
          </dl>
        </section>

        <section aria-labelledby="ask-heading">
          <SectionLabel as="h2">
            <span id="ask-heading">Ask about this repo</span>
          </SectionLabel>
          <ul role="list" className="mt-3 space-y-3">
            {suggestions(files).map((question) => (
              <li key={question}>
                <Link
                  href={`/repos/${repo.id}/chat?q=${encodeURIComponent(question)}`}
                  className="inline-block rounded-chip py-1 text-lg underline decoration-1 underline-offset-4"
                >
                  {question}
                </Link>
              </li>
            ))}
          </ul>
          {chat.available ? null : (
            <p className="mt-3 text-sm text-muted">
              Chat opens once embedding finishes.
            </p>
          )}
        </section>

        <section aria-labelledby="index-heading">
          <SectionLabel as="h2">
            <span id="index-heading">Index status</span>
          </SectionLabel>
          {checklist ? (
            <IndexChecklist items={checklist} />
          ) : (
            <p className="mt-3 text-muted">
              {state.kind === "too_large"
                ? "This repository was not indexed because it is too large."
                : "Indexing stopped before the code was parsed."}
            </p>
          )}
        </section>
      </aside>
    </div>
  );
}
