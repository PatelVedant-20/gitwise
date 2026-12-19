import { describe, expect, it } from "vitest";
import { formatCount, formatWait, timeAgo } from "@/lib/format";

const now = new Date("2026-03-10T12:00:00Z");
const ago = (seconds: number) =>
  new Date(now.getTime() - seconds * 1000).toISOString();

describe("timeAgo", () => {
  it.each([
    [10, "just now"],
    [60, "1 min ago"],
    [300, "5 min ago"],
    [7200, "2 h ago"],
    [86400, "yesterday"],
    [3 * 86400, "3 days ago"],
  ])("%i seconds ago reads %s", (seconds, text) => {
    expect(timeAgo(ago(seconds), now)).toBe(text);
  });

  it("uses a date after a month, and nothing for a bad value", () => {
    expect(timeAgo(ago(60 * 86400), now)).toMatch(/2026/);
    expect(timeAgo("not a date", now)).toBe("");
  });
});

describe("formatters", () => {
  it("groups thousands", () => expect(formatCount(3912)).toBe("3,912"));
  it("formats waits", () => {
    expect(formatWait(1)).toBe("1 second");
    expect(formatWait(42)).toBe("42 seconds");
    expect(formatWait(120)).toBe("2 minutes");
  });
});
