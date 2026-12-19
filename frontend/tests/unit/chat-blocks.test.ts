import { describe, expect, it } from "vitest";
import { parseBlocks, parseInline } from "@/lib/chat/blocks";
import { sliceExcerpt } from "@/lib/chat/excerpt";
import { completionAnnouncement, pairMessages } from "@/lib/chat/history";
import type { ChatMessage } from "@/lib/api/types";

describe("parseBlocks", () => {
  it("makes paragraphs from blank-line separated text and joins wrapped lines", () => {
    expect(parseBlocks("One\nwrapped line.\n\nTwo.")).toEqual([
      { type: "paragraph", text: "One wrapped line." },
      { type: "paragraph", text: "Two." },
    ]);
  });

  it("reads bullet and numbered lists, keeping them apart", () => {
    expect(parseBlocks("Steps:\n- first\n- second\n\n1. one\n2) two")).toEqual([
      { type: "paragraph", text: "Steps:" },
      { type: "list", ordered: false, items: ["first", "second"] },
      { type: "list", ordered: true, items: ["one", "two"] },
    ]);
  });

  it("starts a new list when the kind changes without a blank line", () => {
    expect(parseBlocks("- a\n1. b")).toEqual([
      { type: "list", ordered: false, items: ["a"] },
      { type: "list", ordered: true, items: ["b"] },
    ]);
  });

  it("joins an indented continuation to the item above", () => {
    expect(parseBlocks("- long item\n  continues here\n- next")).toEqual([
      {
        type: "list",
        ordered: false,
        items: ["long item continues here", "next"],
      },
    ]);
  });

  it("keeps a fenced code block exactly, including blank lines and list-like lines", () => {
    expect(
      parseBlocks("Run:\n```bash\n- not a list\n\nnpm test\n```\nDone."),
    ).toEqual([
      { type: "paragraph", text: "Run:" },
      { type: "code", language: "bash", code: "- not a list\n\nnpm test" },
      { type: "paragraph", text: "Done." },
    ]);
  });

  it("treats a fence that has not closed yet as code to the end, as when streaming", () => {
    expect(parseBlocks("```py\nx = 1\ny = ")).toEqual([
      { type: "code", language: "py", code: "x = 1\ny = " },
    ]);
  });

  it("handles empty text, CRLF and text that looks like markup", () => {
    expect(parseBlocks("")).toEqual([]);
    expect(parseBlocks("a\r\n\r\nb")).toHaveLength(2);
    expect(parseBlocks("<script>alert(1)</script>")).toEqual([
      { type: "paragraph", text: "<script>alert(1)</script>" },
    ]);
  });
});

describe("parseInline", () => {
  it("separates inline code and bold from text", () => {
    expect(parseInline("Use `apply_discount` for **every** order")).toEqual([
      { type: "text", text: "Use " },
      { type: "code", text: "apply_discount" },
      { type: "text", text: " for " },
      { type: "strong", text: "every" },
      { type: "text", text: " order" },
    ]);
  });

  it("leaves stray markers as text", () => {
    expect(parseInline("a * b ** c ` d")).toEqual([
      { type: "text", text: "a * b ** c ` d" },
    ]);
  });
});

describe("sliceExcerpt", () => {
  const file = Array.from({ length: 10 }, (_, i) => `line ${i + 1}`).join("\n");

  it("returns the cited lines with their numbers", () => {
    expect(sliceExcerpt(file, 3, 5)).toEqual({
      kind: "lines",
      code: "line 3\nline 4\nline 5",
      start: 3,
      end: 5,
      shownEnd: 5,
      capped: false,
    });
  });

  it("handles one line, and ignores a trailing newline", () => {
    expect(sliceExcerpt("a\nb\n", 2, 2)).toMatchObject({
      kind: "lines",
      code: "b",
      start: 2,
      end: 2,
    });
    expect(sliceExcerpt("a\nb\n", 3, 3)).toEqual({
      kind: "outside",
      fileLines: 2,
    });
  });

  it("clamps an end past the file, and reports a start past it as outside", () => {
    expect(sliceExcerpt(file, 9, 99)).toMatchObject({
      kind: "lines",
      start: 9,
      end: 10,
    });
    expect(sliceExcerpt(file, 11, 12)).toEqual({
      kind: "outside",
      fileLines: 10,
    });
    expect(sliceExcerpt(file, 0, 2)).toEqual({
      kind: "outside",
      fileLines: 10,
    });
  });

  it("cuts a long range at the cap and says so", () => {
    const big = Array.from({ length: 200 }, (_, i) => `l${i + 1}`).join("\n");
    expect(sliceExcerpt(big, 10, 150, 60)).toMatchObject({
      start: 10,
      end: 150,
      shownEnd: 69,
      capped: true,
    });
  });
});

const message = (id: number, role: "user" | "assistant"): ChatMessage => ({
  id,
  role,
  content: `m${id}`,
  citations: [],
  created_at: "2026-03-01T10:00:00Z",
});

describe("pairMessages", () => {
  it("pairs each question with its answer, in order", () => {
    const pairs = pairMessages([
      message(1, "user"),
      message(2, "assistant"),
      message(3, "user"),
      message(4, "assistant"),
    ]);
    expect(pairs.map((p) => [p.question?.id, p.answer?.id])).toEqual([
      [1, 2],
      [3, 4],
    ]);
  });

  it("keeps a question whose answer was never saved", () => {
    const pairs = pairMessages([
      message(1, "user"),
      message(2, "user"),
      message(3, "assistant"),
    ]);
    expect(pairs.map((p) => [p.question?.id, p.answer?.id])).toEqual([
      [1, undefined],
      [2, 3],
    ]);
  });

  it("shows an answer with no question before it on its own", () => {
    expect(
      pairMessages([message(5, "assistant")]).map((p) => [
        p.question,
        p.answer?.id,
      ]),
    ).toEqual([[null, 5]]);
    expect(pairMessages([])).toEqual([]);
  });
});

describe("completionAnnouncement", () => {
  it("announces completion with the citation count, and stop, and nothing while streaming", () => {
    expect(completionAnnouncement("done", 2)).toBe(
      "Answer complete. 2 citations verified.",
    );
    expect(completionAnnouncement("done", 1)).toBe(
      "Answer complete. 1 citation verified.",
    );
    expect(completionAnnouncement("done", 0)).toBe("Answer complete.");
    expect(completionAnnouncement("stopped", 0)).toBe("Answer stopped.");
    for (const status of ["idle", "sending", "streaming", "error"] as const) {
      expect(completionAnnouncement(status, 3)).toBe("");
    }
  });
});
