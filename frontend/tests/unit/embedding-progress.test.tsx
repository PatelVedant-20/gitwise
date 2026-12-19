import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { RepoHeader } from "@/components/repos/repo-header";
import { RepoStatus } from "@/components/repos/repo-status";
import { applyProgress } from "@/lib/repos/use-repo";
import {
  chunkProgress,
  chunkText,
  progressSignature,
  repoState,
  searchCoverage,
} from "@/lib/repos/status";
import { parseProgressEvent } from "@/lib/repos/follow-job";
import { axeViolations } from "../helpers/axe";
import { makeRepo } from "../helpers/render";

const embedding = (extra: object = {}) =>
  makeRepo({
    status: "ready",
    job: {
      stage: "embedding",
      progress: 88,
      chunks_total: 1803,
      chunks_keyword_only: 903,
      chunks_capped: 84,
      chunks_embedded: 412,
      chunks_to_embed: 900,
      ...extra,
    },
  });

describe("chunk counts", () => {
  it("reads 'x of y' only once embedding has counted something", () => {
    expect(chunkProgress(embedding().job)).toEqual({
      embedded: 412,
      total: 900,
    });
    expect(chunkText({ embedded: 1234, total: 5678 })).toBe(
      "1,234 of 5,678 chunks",
    );
    expect(chunkProgress(embedding({ chunks_embedded: null }).job)).toBeNull();
    expect(chunkProgress(embedding({ chunks_to_embed: 0 }).job)).toBeNull();
    expect(chunkProgress(null)).toBeNull();
  });

  it("never reports more done than there is to do", () => {
    expect(chunkProgress(embedding({ chunks_embedded: 950 }).job)).toEqual({
      embedded: 900,
      total: 900,
    });
  });

  it("rides along on the working and the waiting state", () => {
    expect(repoState(embedding())).toMatchObject({
      kind: "working",
      chunks: { embedded: 412, total: 900 },
    });
    const waiting = repoState(
      embedding({
        error_code: "waiting_for_quota",
        error: "Paused: the free daily AI limit is used up.",
      }),
    );
    expect(waiting).toMatchObject({
      kind: "waiting_for_quota",
      chunks: { embedded: 412, total: 900 },
      message: "Paused: the free daily AI limit is used up.",
    });
  });

  it("is not shown before the embedding stage", () => {
    const state = repoState(
      makeRepo({
        status: "indexing",
        job: {
          stage: "parsing",
          progress: 40,
          chunks_embedded: 5,
          chunks_to_embed: 9,
        },
      }),
    );
    expect(state).toMatchObject({ kind: "working", chunks: null });
  });

  it("changes the progress signature, so polling backs off from the start again", () => {
    expect(progressSignature([embedding()])).not.toBe(
      progressSignature([embedding({ chunks_embedded: 413 })]),
    );
  });
});

describe("what search covers", () => {
  it("says how many chunks are searched by words only, and why", () => {
    expect(searchCoverage(embedding().job)).toBe(
      "Search by meaning covers 900 of 1,803 chunks. 903 are searched by words only: " +
        "819 in test or generated files and 84 past the size limit.",
    );
  });

  it("names just the reason that applies", () => {
    expect(searchCoverage(embedding({ chunks_capped: 0 }).job)).toContain(
      "903 in test or generated files.",
    );
    expect(
      searchCoverage(
        embedding({ chunks_keyword_only: 84, chunks_capped: 84 }).job,
      ),
    ).toContain("84 are searched by words only: 84 past the size limit.");
  });

  it("is silent when everything is embedded or nothing was recorded", () => {
    expect(
      searchCoverage(embedding({ chunks_keyword_only: 0 }).job),
    ).toBeNull();
    expect(searchCoverage(embedding({ chunks_total: null }).job)).toBeNull();
    expect(
      searchCoverage(embedding({ chunks_keyword_only: null }).job),
    ).toBeNull();
    expect(searchCoverage(null)).toBeNull();
  });
});

describe("events", () => {
  it("parses the counts and tolerates their absence", () => {
    expect(
      parseProgressEvent(
        '{"stage":"embedding","progress":88,"error_code":null,"error":null,"chunks_embedded":50,"chunks_to_embed":900}',
      ),
    ).toMatchObject({ chunks_embedded: 50, chunks_to_embed: 900 });
    expect(
      parseProgressEvent('{"stage":"parsing","progress":30}'),
    ).toMatchObject({ chunks_embedded: null, chunks_to_embed: null });
    expect(
      parseProgressEvent(
        '{"stage":"embedding","progress":88,"chunks_embedded":-4,"chunks_to_embed":"9"}',
      ),
    ).toMatchObject({ chunks_embedded: null, chunks_to_embed: null });
  });

  it("puts them into the cached job, keeping the last known counts when one is absent", () => {
    const repo = embedding();
    const next = applyProgress(repo, {
      stage: "embedding",
      progress: 89,
      error_code: null,
      error: null,
      chunks_embedded: 500,
      chunks_to_embed: 900,
    });
    expect(next.job).toMatchObject({
      chunks_embedded: 500,
      chunks_to_embed: 900,
    });
    const kept = applyProgress(next, {
      stage: "summarizing",
      progress: 95,
      error_code: null,
      error: null,
      chunks_embedded: null,
      chunks_to_embed: null,
    });
    expect(kept.job).toMatchObject({
      chunks_embedded: 500,
      chunks_to_embed: 900,
    });
    expect(kept.job?.chunks_keyword_only).toBe(903); // The policy counts are untouched
  });
});

describe("the repository header", () => {
  it("shows x of y chunks, and announces only the stage", () => {
    render(<RepoHeader repo={embedding()} mode="live" />);
    const bar = screen.getByRole("progressbar");
    expect(bar).toHaveAttribute(
      "aria-valuetext",
      "Embedding, 412 of 900 chunks, 88%",
    );
    expect(screen.getByText("412 of 900 chunks embedded")).toBeInTheDocument();
    // The live region never holds a number that changes with every batch.
    const status = screen.getByRole("status");
    expect(status).toHaveTextContent(/^Embedding\. You can browse the files/);
    expect(status).not.toHaveTextContent(/\d/);
  });

  it("keeps the same live text while the count moves, so nothing is re-announced", () => {
    const { rerender } = render(<RepoHeader repo={embedding()} mode="live" />);
    const before = screen.getByRole("status").textContent;
    rerender(
      <RepoHeader
        repo={embedding({ chunks_embedded: 413, progress: 88 })}
        mode="live"
      />,
    );
    expect(screen.getByRole("status").textContent).toBe(before);
    expect(screen.getByText("413 of 900 chunks embedded")).toBeInTheDocument();
  });

  it("reserves the count line before any count exists, so the page does not move", () => {
    const repo = makeRepo({
      status: "indexing",
      job: { stage: "parsing", progress: 40 },
    });
    const { container } = render(<RepoHeader repo={repo} mode="live" />);
    const line = container.querySelector("p.min-h-5");
    expect(line).not.toBeNull();
    expect(line).toBeEmptyDOMElement();
  });

  it("says plainly that a quota pause resumes by itself, in the amber style", () => {
    const repo = embedding({
      error_code: "waiting_for_quota",
      error:
        "Paused: the free daily AI limit for search is used up. You can browse the code now; it resumes automatically in about 1 hour 12 minutes (around 14:12 UTC).",
    });
    render(<RepoHeader repo={repo} mode="live" />);
    const [stage, announcement] = screen.getAllByRole("status");
    expect(stage).toHaveTextContent(
      "Embedding paused for quota. It resumes automatically",
    );
    expect(announcement).toHaveTextContent("free daily AI limit");
    const notice = screen.getByText(/free daily AI limit/);
    expect(notice).toHaveTextContent("around 14:12 UTC");
    expect(notice.closest("[class*='warn']")).not.toBeNull();
    expect(screen.queryByRole("alert")).toBeNull(); // Not an error
    expect(screen.getByText("412 of 900 chunks embedded")).toBeInTheDocument();
    expect(screen.getByText("Waiting for quota")).toBeInTheDocument();
  });

  it("falls back to the standard words when the server gave none", () => {
    render(
      <RepoHeader
        repo={embedding({ error_code: "waiting_for_quota", error: null })}
        mode="live"
      />,
    );
    expect(
      screen.getByText(/resumes automatically, so you can leave/),
    ).toBeInTheDocument();
  });

  it("explains the words-only chunks, also once the repository is ready", () => {
    render(
      <RepoHeader
        repo={makeRepo({
          job: {
            stage: "done",
            chunks_total: 1803,
            chunks_keyword_only: 903,
            chunks_capped: 84,
          },
        })}
        mode="idle"
      />,
    );
    expect(
      screen.getByText(/Search by meaning covers 900 of 1,803 chunks/),
    ).toBeInTheDocument();
  });

  it("has no accessibility violations while embedding, paused, or ready", async () => {
    for (const repo of [
      embedding(),
      embedding({
        error_code: "waiting_for_quota",
        error: "Waiting for the free AI quota.",
      }),
      makeRepo({
        job: { chunks_total: 10, chunks_keyword_only: 4, chunks_capped: 0 },
      }),
    ]) {
      const { container, unmount } = render(
        <RepoHeader repo={repo} mode="live" />,
      );
      expect(await axeViolations(container)).toEqual([]);
      unmount();
    }
  });
});

describe("the dashboard row", () => {
  it("puts the counts in the progress bar's spoken value", () => {
    render(<RepoStatus state={repoState(embedding())} name="example/sample" />);
    const bar = screen.getByRole("progressbar");
    expect(bar).toHaveAttribute(
      "aria-valuetext",
      "Embedding, 412 of 900 chunks, 88%",
    );
    expect(
      within(bar.parentElement as HTMLElement).getByText("88%"),
    ).toBeInTheDocument();
  });

  it("does the same when paused", () => {
    const repo = embedding({ error_code: "waiting_for_quota" });
    render(<RepoStatus state={repoState(repo)} name="example/sample" />);
    expect(screen.getByRole("progressbar")).toHaveAttribute(
      "aria-valuetext",
      "Embedding paused for quota, 412 of 900 chunks, 88%",
    );
  });
});
