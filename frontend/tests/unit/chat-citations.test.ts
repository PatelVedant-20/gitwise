import { describe, expect, it } from "vitest";
import {
  describeLines,
  lineHash,
  parseCitations,
  shortLines,
  uniqueCitations,
} from "@/lib/chat/citations";

const cite = (path: string, start: number, end: number, raw: string) => ({
  type: "citation" as const,
  path,
  start,
  end,
  raw,
});

describe("parseCitations", () => {
  it("reads the canonical form between text", () => {
    expect(
      parseCitations("It sums prices [app/service.py:L8-L13] then taxes."),
    ).toEqual([
      { type: "text", text: "It sums prices " },
      cite("app/service.py", 8, 13, "[app/service.py:L8-L13]"),
      { type: "text", text: " then taxes." },
    ]);
  });

  it("reads a single-line citation written L12-L12", () => {
    expect(parseCitations("[a.py:L12-L12]")).toEqual([
      cite("a.py", 12, 12, "[a.py:L12-L12]"),
    ]);
  });

  it("also reads the looser forms a model streams before the text is checked", () => {
    expect(parseCitations("[a.py:L10]")).toEqual([
      cite("a.py", 10, 10, "[a.py:L10]"),
    ]);
    expect(parseCitations("[a.py:L10-42]")).toEqual([
      cite("a.py", 10, 42, "[a.py:L10-42]"),
    ]);
    expect(parseCitations("[a.py:L10\u2013L42]")).toEqual([
      cite("a.py", 10, 42, "[a.py:L10\u2013L42]"),
    ]);
    expect(parseCitations("[a.py: L3 - L4]")[0]).toMatchObject({
      type: "citation",
      start: 3,
      end: 4,
    });
  });

  it("cleans a leading ./ and backticks from the path", () => {
    expect(parseCitations("[./src/a.ts:L1-L2]")[0]).toMatchObject({
      path: "src/a.ts",
    });
    expect(parseCitations("[`src/a.ts`:L1-L2]")[0]).toMatchObject({
      path: "src/a.ts",
    });
  });

  it("keeps paths with spaces, dots and dashes", () => {
    expect(parseCitations("[my dir/a-b.test.ts:L5-L6]")[0]).toMatchObject({
      path: "my dir/a-b.test.ts",
    });
  });

  it("finds several citations, in order", () => {
    const segments = parseCitations("A [a.py:L1-L2] and B [b/c.py:L30-L31].");
    expect(segments.filter((s) => s.type === "citation")).toHaveLength(2);
    expect(
      segments.map((s) => (s.type === "text" ? s.text : s.raw)).join(""),
    ).toBe("A [a.py:L1-L2] and B [b/c.py:L30-L31].");
  });

  it("leaves things that are not citations alone", () => {
    for (const text of [
      "see [1] and [note]",
      "items[0:5] and [10:30]",
      "[a link](https://example.com/x:L1-L2)",
      "[a.py:L10-]",
      "[a.py:Lx]",
      "no brackets at all",
    ]) {
      expect(parseCitations(text)).toEqual([{ type: "text", text }]);
    }
  });

  it("does not turn a reversed range or line 0 into a citation", () => {
    expect(parseCitations("[a.py:L9-L3]")).toEqual([
      { type: "text", text: "[a.py:L9-L3]" },
    ]);
    expect(parseCitations("[a.py:L0-L3]")).toEqual([
      { type: "text", text: "[a.py:L0-L3]" },
    ]);
  });

  it("handles empty text, an unfinished citation while streaming, and nested brackets", () => {
    expect(parseCitations("")).toEqual([]);
    expect(parseCitations("so far [app/serv")).toEqual([
      { type: "text", text: "so far [app/serv" },
    ]);
    expect(parseCitations("x [[a.py:L1-L2]]")).toEqual([
      { type: "text", text: "x [" },
      cite("a.py", 1, 2, "[a.py:L1-L2]"),
      { type: "text", text: "]" },
    ]);
  });

  it("never puts the matched text into markup: segments are data", () => {
    const [segment] = parseCitations("[<img src=x onerror=alert(1)>.py:L1-L2]");
    expect(segment).toMatchObject({
      type: "citation",
      path: "<img src=x onerror=alert(1)>.py",
    });
  });

  it("keeps all text, so joining the segments gives the original back", () => {
    const text = "Line one [a.py:L1-L2]\nline two [b.py:L3] end [oops";
    const joined = parseCitations(text)
      .map((s) => (s.type === "text" ? s.text : s.raw))
      .join("");
    expect(joined).toBe(text);
  });
});

describe("line formatting", () => {
  it("says a single line as 'line 12', including for L12-L12", () => {
    expect(describeLines(12, 12)).toBe("line 12");
    expect(describeLines(10, 42)).toBe("lines 10 to 42");
  });

  it("gives a short chip label and a viewer hash", () => {
    expect(shortLines(12, 12)).toBe("L12");
    expect(shortLines(10, 42)).toBe("L10-L42");
    expect(lineHash(12, 12)).toBe("#L12");
    expect(lineHash(8, 13)).toBe("#L8-L13");
  });
});

describe("uniqueCitations", () => {
  it("lists each citation once, in first-seen order", () => {
    const segments = parseCitations(
      "[a.py:L1-L2] [b.py:L3] [a.py:L1-L2] [a.py:L1-L3]",
    );
    expect(
      uniqueCitations(segments).map((c) => `${c.path}:${c.start}-${c.end}`),
    ).toEqual(["a.py:1-2", "b.py:3-3", "a.py:1-3"]);
  });
});
