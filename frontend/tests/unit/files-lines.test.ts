import { describe, expect, it } from "vitest";
import { explainErrorMessage } from "@/lib/files/explain";
import {
  hashFor,
  parseLineInput,
  selectLine,
  shareUrl,
} from "@/lib/files/lines";
import { ApiError } from "@/lib/api/error";

describe("selectLine", () => {
  it("selects one line on click", () => {
    expect(selectLine(null, 12, false)).toEqual({ start: 12, end: 12 });
    expect(selectLine({ start: 3, end: 9 }, 12, false)).toEqual({
      start: 12,
      end: 12,
    });
  });
  it("stretches from the first selected line on Shift-click, in either direction", () => {
    expect(selectLine({ start: 8, end: 8 }, 13, true)).toEqual({
      start: 8,
      end: 13,
    });
    expect(selectLine({ start: 8, end: 13 }, 3, true)).toEqual({
      start: 3,
      end: 8,
    });
    expect(selectLine(null, 5, true)).toEqual({ start: 5, end: 5 });
  });
});

describe("parseLineInput", () => {
  it("reads a line or range, and clamps the end to the file", () => {
    expect(parseLineInput("12", 50)).toEqual({ start: 12, end: 12 });
    expect(parseLineInput(" 8 - 13 ", 50)).toEqual({ start: 8, end: 13 });
    expect(parseLineInput("L8-L13", 50)).toEqual({ start: 8, end: 13 });
    expect(parseLineInput("8\u201313", 50)).toEqual({ start: 8, end: 13 });
    expect(parseLineInput("40-99", 50)).toEqual({ start: 40, end: 50 });
  });
  it("rejects anything else", () => {
    for (const text of ["", "abc", "0", "9-3", "51", "1-2-3", "-4"]) {
      expect(parseLineInput(text, 50)).toBeNull();
    }
  });
});

describe("links", () => {
  it("builds the hash and the shareable address", () => {
    expect(hashFor({ start: 8, end: 13 })).toBe("#L8-L13");
    expect(hashFor({ start: 12, end: 12 })).toBe("#L12");
    expect(
      shareUrl("https://x.test", "/repos/3/files", "?path=a.py", {
        start: 8,
        end: 13,
      }),
    ).toBe("https://x.test/repos/3/files?path=a.py#L8-L13");
    expect(
      shareUrl("https://x.test", "/repos/3/files", "?path=a.py", null),
    ).toBe("https://x.test/repos/3/files?path=a.py");
  });
});

describe("explainErrorMessage", () => {
  const err = (status: number, retryAfterSeconds?: number) =>
    new ApiError({
      status,
      code: "x",
      message: "RAW SERVER TEXT",
      retryAfterSeconds,
    });
  it("explains each refusal in our words", () => {
    expect(explainErrorMessage(err(404))).toMatch(/not in the index/);
    expect(explainErrorMessage(err(422))).toMatch(/cannot be explained/);
    expect(explainErrorMessage(err(429, 45))).toMatch(
      /Try again in 45 seconds/,
    );
    expect(explainErrorMessage(err(429))).toMatch(/Try again shortly/);
    expect(explainErrorMessage(err(503))).toMatch(/not available right now/);
    expect(explainErrorMessage(err(0))).toMatch(/Could not reach/);
    expect(explainErrorMessage(err(500))).toMatch(/could not be made/);
    expect(explainErrorMessage(new Error("x"))).toMatch(/Something went wrong/);
    for (const s of [404, 422, 429, 503, 500])
      expect(explainErrorMessage(err(s))).not.toContain("RAW");
  });
});
