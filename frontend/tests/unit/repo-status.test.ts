import { describe, expect, it } from "vitest";
import {
  isSettled,
  pollDelay,
  progressSignature,
  repoState,
  stateMessage,
} from "@/lib/repos/status";
import { makeRepo } from "../helpers/render";

describe("repoState", () => {
  it("is ready when the job is done", () => {
    expect(repoState(makeRepo())).toEqual({ kind: "ready" });
  });

  it("is ready when there is no job but the repository is ready", () => {
    expect(repoState(makeRepo({ job: null }))).toEqual({ kind: "ready" });
  });

  it("is working, and browsable, once the repository is ready but embedding continues", () => {
    const repo = makeRepo({
      status: "ready",
      job: { stage: "embedding", progress: 62 },
    });
    expect(repoState(repo)).toEqual({
      kind: "working",
      stage: "embedding",
      progress: 62,
      browsable: true,
      chunks: null,
    });
    expect(stateMessage(repoState(repo))).toBe(
      "Browsing works while embedding finishes.",
    );
  });

  it("is not browsable while downloading", () => {
    const state = repoState(
      makeRepo({
        status: "indexing",
        job: { stage: "downloading", progress: 10 },
      }),
    );
    expect(state).toMatchObject({ kind: "working", browsable: false });
    expect(stateMessage(state)).toBe("Downloading the repository.");
  });

  it("says a queued job is waiting to start", () => {
    expect(
      stateMessage(
        repoState(
          makeRepo({ status: "queued", job: { stage: "queued", progress: 0 } }),
        ),
      ),
    ).toBe("Waiting to start.");
  });

  it("treats a quota pause as waiting, not as a failure", () => {
    const state = repoState(
      makeRepo({
        job: {
          stage: "embedding",
          progress: 40,
          error_code: "waiting_for_quota",
          error: "paused",
        },
      }),
    );
    expect(state.kind).toBe("waiting_for_quota");
    expect(
      isSettled(
        makeRepo({
          job: { stage: "embedding", error_code: "waiting_for_quota" },
        }),
      ),
    ).toBe(false);
  });

  it("is failed only when the stage is failed, and shows the job's message", () => {
    const failed = repoState(
      makeRepo({
        status: "failed",
        job: { stage: "failed", error: "Download failed." },
      }),
    );
    expect(failed).toEqual({
      kind: "failed",
      message: "Download failed.",
      browsable: false,
    });
    // An error code on a job that has not failed does not make it a failure.
    const notFailed = repoState(
      makeRepo({
        job: { stage: "parsing", error_code: "something", error: "x" },
      }),
    );
    expect(notFailed.kind).toBe("working");
  });

  it("recognises too large from the job flag", () => {
    const state = repoState(
      makeRepo({
        status: "failed",
        job: {
          stage: "failed",
          error_code: "repo_too_large",
          too_large: true,
          error: "Over the 50 MB limit.",
        },
      }),
    );
    expect(state).toEqual({
      kind: "too_large",
      message: "Over the 50 MB limit.",
    });
  });

  it("clamps odd progress values", () => {
    expect(
      repoState(makeRepo({ job: { stage: "parsing", progress: 140 } })),
    ).toMatchObject({ progress: 100 });
    expect(
      repoState(makeRepo({ job: { stage: "parsing", progress: -5 } })),
    ).toMatchObject({ progress: 0 });
  });
});

describe("isSettled", () => {
  it("is true for ready, failed and too large, false while working", () => {
    expect(isSettled(makeRepo())).toBe(true);
    expect(isSettled(makeRepo({ job: { stage: "failed" } }))).toBe(true);
    expect(
      isSettled(makeRepo({ job: { stage: "failed", too_large: true } })),
    ).toBe(true);
    expect(isSettled(makeRepo({ job: { stage: "parsing" } }))).toBe(false);
  });
});

describe("pollDelay", () => {
  it("starts at 3 seconds, grows 1.5x and stops at 30 seconds", () => {
    expect([0, 1, 2, 3].map((n) => pollDelay(n, false))).toEqual([
      3000, 4500, 6750, 10125,
    ]);
    expect(pollDelay(20, false)).toBe(30000);
  });

  it("polls a quota wait no faster than every 15 seconds", () => {
    expect(pollDelay(0, true)).toBe(15000);
    expect(pollDelay(20, true)).toBe(30000);
  });
});

describe("progressSignature", () => {
  it("changes when progress changes and not otherwise", () => {
    const a = makeRepo({ id: 1, job: { stage: "parsing", progress: 10 } });
    const b = makeRepo({ id: 1, job: { stage: "parsing", progress: 20 } });
    expect(progressSignature([a])).toBe(progressSignature([a]));
    expect(progressSignature([a])).not.toBe(progressSignature([b]));
  });
});

describe("languageName", () => {
  it("uses proper names, and capitalizes unknown ones", async () => {
    const { languageName } = await import("@/lib/repos/status");
    expect(languageName("typescript")).toBe("TypeScript");
    expect(languageName("cpp")).toBe("C++");
    expect(languageName("zig")).toBe("Zig");
  });
});
