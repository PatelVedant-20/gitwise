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
        message: "Over the 50 MB limit. Try a smaller repository.",
      });
    }
  });
});

describe("too-large message", () => {
  it("adds the next step when the message does not say it", () => {
    const repo = makeRepo({
      status: "failed",
      job: {
        stage: "failed",
        error_code: "repo_too_large",
        too_large: true,
        error: "This repository is 80 MB. The limit is 50 MB.",
      },
    });
    expect(availability(repo, "files")).toEqual({
      available: false,
      tone: "bad",
      message:
        "This repository is 80 MB. The limit is 50 MB. Try a smaller repository.",
    });
  });

  it("does not repeat a next step the message already has, and has no title", () => {
    const result = availability(tooLarge, "chat");
    expect(result).toEqual({
      available: false,
      tone: "bad",
      message: "Over the 50 MB limit. Try a smaller repository.",
    });
  });
});

describe("sectionFromPath", () => {
  it.each([
    ["/repos/3", "overview"],
    ["/repos/3/chat", "chat"],
    ["/repos/3/files", "files"],
    ["/repos/3/files/some/path", "files"],
    ["/repos/3/graph", "graph"],
    ["/repos/3/analysis", "analysis"],
    ["/repos/3/chatter", "overview"],
    ["/repos/33/chat", "overview"],
  ])("%s is %s", async (path, section) => {
    const { sectionFromPath } = await import("@/lib/repos/availability");
    expect(sectionFromPath(path, 3)).toBe(section);
  });
});
