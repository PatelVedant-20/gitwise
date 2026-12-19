import { describe, expect, it } from "vitest";
import type { Architecture } from "@/lib/api/types";
import {
  indexChecklist,
  keyFiles,
  paragraphs,
  splitInlineCode,
  stackItems,
  suggestions,
} from "@/lib/repos/overview";
import { makeRepo } from "../helpers/render";

const group = (
  label: string,
  loc: number,
  key_files: string[],
): Architecture["groups"][number] => ({
  id: `folder:${label}`,
  path: label,
  label,
  description: "",
  files: 1,
  loc,
  languages: [],
  key_files,
});

const architecture = (groups: Architecture["groups"]): Architecture => ({
  repo_id: 3,
  source: "deterministic",
  depth: 1,
  groups,
  connections: [],
  truncated: false,
});

describe("splitInlineCode", () => {
  it("separates code from text", () => {
    expect(
      splitInlineCode("The backend in `app/` and the client in `web/` talk."),
    ).toEqual([
      { code: false, text: "The backend in " },
      { code: true, text: "app/" },
      { code: false, text: " and the client in " },
      { code: true, text: "web/" },
      { code: false, text: " talk." },
    ]);
  });

  it("leaves an unmatched backtick as text, and handles no code at all", () => {
    expect(splitInlineCode("a ` b")).toEqual([{ code: false, text: "a ` b" }]);
    expect(splitInlineCode("plain")).toEqual([{ code: false, text: "plain" }]);
    expect(splitInlineCode("")).toEqual([]);
  });

  it("never turns text into markup", () => {
    expect(splitInlineCode("`<script>alert(1)</script>`")).toEqual([
      { code: true, text: "<script>alert(1)</script>" },
    ]);
  });
});

describe("paragraphs", () => {
  it("splits on blank lines and joins wrapped lines", () => {
    expect(paragraphs("One\nwrapped.\n\n\nTwo.\n")).toEqual([
      "One wrapped.",
      "Two.",
    ]);
    expect(paragraphs("   ")).toEqual([]);
  });
});

describe("stackItems", () => {
  it("lists languages, frameworks and tools once each, with versions", () => {
    expect(
      stackItems({
        languages: [
          { name: "python", loc: 100, share: 0.7 },
          { name: "TypeScript", loc: 40, share: 0.3 },
        ],
        frameworks: [
          { name: "Flask", version: "3.0", source: "requirements.txt" },
        ],
        tools: [
          { name: "pytest", version: null, source: "x" },
          { name: "Python", version: null, source: "x" },
        ],
        manifests: [],
      }),
    ).toEqual(["Python", "TypeScript", "Flask 3.0", "pytest"]);
  });

  it("is empty without a stack", () => {
    expect(stackItems(null)).toEqual([]);
    expect(stackItems(undefined)).toEqual([]);
  });
});

describe("keyFiles", () => {
  it("takes the top file of each group, largest group first, then more", () => {
    const result = keyFiles(
      architecture([
        group("Small", 10, ["s/a.py", "s/b.py"]),
        group("Big", 500, ["b/x.py", "b/y.py", "b/z.py"]),
      ]),
      4,
    );
    expect(result.map((f) => f.path)).toEqual([
      "b/x.py",
      "s/a.py",
      "b/y.py",
      "s/b.py",
    ]);
    expect(result[0]).toEqual({ path: "b/x.py", group: "Big" });
  });

  it("does not repeat a file or exceed the limit, and copes with nothing", () => {
    expect(
      keyFiles(
        architecture([group("A", 1, ["a.py"]), group("B", 1, ["a.py"])]),
      ).map((f) => f.path),
    ).toEqual(["a.py"]);
    expect(
      keyFiles(architecture([group("A", 1, ["1", "2", "3"])]), 2),
    ).toHaveLength(2);
    expect(keyFiles(undefined)).toEqual([]);
    expect(keyFiles(architecture([]))).toEqual([]);
  });
});

describe("suggestions", () => {
  it("names the top key file when there is one", () => {
    expect(suggestions([{ path: "app/service.py", group: "app" }])).toEqual([
      "What does this repository do?",
      "What does service.py do?",
      "Which files change most often?",
    ]);
  });

  it("falls back to a generic question", () => {
    expect(suggestions([])[1]).toBe("How do I run and test it?");
  });
});

describe("indexChecklist", () => {
  const states = (items: ReturnType<typeof indexChecklist>) =>
    items?.map((i) => `${i.id}:${i.state}`);

  it("is all done for a finished repository with a summary", () => {
    const items = indexChecklist(makeRepo({ chunk_count: 31 }), true);
    expect(states(items)).toEqual([
      "download:done",
      "parse:done",
      "embed:done",
      "summary:done",
    ]);
    expect(items?.map((i) => i.label)).toEqual([
      "Downloaded and filtered",
      "Parsed into 31 chunks",
      "Embedded",
      "Summary written",
    ]);
  });

  it("shows embedding in progress with its percentage", () => {
    const items = indexChecklist(
      makeRepo({
        status: "ready",
        job: { stage: "embedding", progress: 62 },
        chunk_count: 3912,
      }),
      false,
    );
    expect(states(items)).toEqual([
      "download:done",
      "parse:done",
      "embed:active",
      "summary:pending",
    ]);
    expect(items?.[1].label).toBe("Parsed into 3,912 chunks");
    expect(items?.[2].label).toBe("Embedding (62%)");
  });

  it("shows parsing in progress with later steps waiting", () => {
    const items = indexChecklist(
      makeRepo({ status: "indexing", job: { stage: "parsing", progress: 20 } }),
      false,
    );
    expect(states(items)).toEqual([
      "download:done",
      "parse:active",
      "embed:pending",
      "summary:pending",
    ]);
  });

  it("marks a quota pause as paused, not failed", () => {
    const items = indexChecklist(
      makeRepo({
        job: {
          stage: "embedding",
          progress: 40,
          error_code: "waiting_for_quota",
        },
      }),
      false,
    );
    expect(states(items)).toContain("embed:paused");
    expect(items?.find((i) => i.id === "embed")?.label).toBe(
      "Embedding paused for quota",
    );
  });

  it("marks the summary step active while summarizing", () => {
    const items = indexChecklist(
      makeRepo({ job: { stage: "summarizing", progress: 95 } }),
      false,
    );
    expect(states(items)).toEqual([
      "download:done",
      "parse:done",
      "embed:done",
      "summary:active",
    ]);
  });

  it("marks embedding failed when only the search index failed", () => {
    const items = indexChecklist(
      makeRepo({
        status: "ready",
        job: { stage: "failed", error: "x", error_code: "embedding_failed" },
      }),
      false,
    );
    expect(states(items)).toContain("embed:failed");
    expect(items?.[0].state).toBe("done");
  });

  it("has no checklist when nothing was parsed or the repository is too large", () => {
    expect(
      indexChecklist(
        makeRepo({ status: "failed", job: { stage: "failed" } }),
        false,
      ),
    ).toBeNull();
    expect(
      indexChecklist(
        makeRepo({
          status: "failed",
          job: {
            stage: "failed",
            too_large: true,
            error_code: "repo_too_large",
          },
        }),
        false,
      ),
    ).toBeNull();
  });
});
