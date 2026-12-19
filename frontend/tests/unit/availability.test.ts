import { describe, expect, it } from "vitest";
import { availability, SECTIONS } from "@/lib/repos/availability";
import { makeRepo } from "../helpers/render";

const ready = makeRepo();
const parsing = makeRepo({
  status: "indexing",
  job: { stage: "parsing", progress: 30 },
});
const embedding = makeRepo({
  status: "ready",
  job: { stage: "embedding", progress: 62 },
});
const quota = makeRepo({
  status: "ready",
  job: { stage: "embedding", progress: 62, error_code: "waiting_for_quota" },
});
const failedBeforeParse = makeRepo({
  status: "failed",
  job: { stage: "failed", error: "Download failed." },
});
const searchFailed = makeRepo({
  status: "ready",
  job: {
    stage: "failed",
    error_code: "embedding_failed",
    error: "The code is indexed and can be browsed.",
  },
});
const tooLarge = makeRepo({
  status: "failed",
  job: {
    stage: "failed",
    error_code: "repo_too_large",
    too_large: true,
    error: "Over the 50 MB limit.",
  },
});

const browse = ["files", "graph", "analysis"] as const;

describe("availability", () => {
  it("lists the five sections in order", () => {
    expect(SECTIONS.map((s) => s.label)).toEqual([
      "Overview",
      "Chat",
      "Files",
      "Graph",
      "Analysis",
    ]);
  });

  it("always opens the overview, whatever the state", () => {
    for (const repo of [ready, parsing, quota, failedBeforeParse, tooLarge]) {
      expect(availability(repo, "overview")).toEqual({ available: true });
    }
  });

  it("opens everything for a repository that is ready", () => {
    for (const section of [...browse, "chat"] as const) {
      expect(availability(ready, section)).toEqual({ available: true });
    }
  });

  it("holds files, graph and analysis back until parsing is done, and says so", () => {
    for (const section of browse) {
      const result = availability(parsing, section);
      expect(result).toMatchObject({
        available: false,
        tone: "info",
        title: "Still indexing",
      });
      expect(result.available === false && result.message).toContain(
        "Parsing (30%)",
      );
    }
  });

  it("opens browsing while embedding runs, but holds chat with a progress message", () => {
    for (const section of browse)
      expect(availability(embedding, section)).toEqual({ available: true });
    expect(availability(embedding, "chat")).toMatchObject({
      available: false,
      tone: "info",
      title: "Chat opens when embedding finishes",
      message: "Embedding is at 62%. You can browse the files meanwhile.",
    });
  });

  it("explains a quota wait in amber for chat and still allows browsing", () => {
    for (const section of browse)
      expect(availability(quota, section)).toEqual({ available: true });
    expect(availability(quota, "chat")).toMatchObject({
      available: false,
      tone: "warn",
      title: "Waiting for free-tier API quota",
    });
  });

  it("blocks everything but the overview when the import failed before parsing", () => {
    for (const section of [...browse, "chat"] as const) {
      expect(availability(failedBeforeParse, section)).toMatchObject({
        available: false,
        tone: "bad",
        title: "Indexing failed",
        message: "Download failed.",
      });
    }
  });

  it("lets a repository whose search failed still be browsed, but not chatted with", () => {
    for (const section of browse)
      expect(availability(searchFailed, section)).toEqual({ available: true });
    expect(availability(searchFailed, "chat")).toMatchObject({
      available: false,
      tone: "bad",
      title: "Chat is not available",
    });
  });

  it("shows the too-large message on every gated section", () => {
    for (const section of [...browse, "chat"] as const) {
      expect(availability(tooLarge, section)).toMatchObject({
        available: false,
        tone: "bad",
        title: "This repository is too large",
        message: "Over the 50 MB limit.",
      });
    }
  });
});
