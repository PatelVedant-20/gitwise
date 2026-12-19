import { lineHash } from "@/lib/chat/citations";
import type { LineRange } from "./hash";

/**
 * The range after a click on a line number. A plain click selects that line; Shift-click
 * stretches the existing selection to the clicked line, in either direction.
 */
export function selectLine(
  current: LineRange | null,
  line: number,
  extend: boolean,
): LineRange {
  if (!extend || current === null) return { start: line, end: line };
  const anchor = current.start;
  return { start: Math.min(anchor, line), end: Math.max(anchor, line) };
}

/** Reads what a person types in the "lines" box: `12`, `8-13`, `L8-L13`. Null if it is not lines. */
export function parseLineInput(input: string, total: number): LineRange | null {
  const match = /^\s*L?(\d{1,9})\s*(?:[-\u2013]\s*L?(\d{1,9}))?\s*$/i.exec(
    input,
  );
  if (!match) return null;
  const start = Number(match[1]);
  const end = match[2] === undefined ? start : Number(match[2]);
  if (start < 1 || end < start || start > total) return null;
  return { start, end: Math.min(end, total) };
}

export const hashFor = (range: LineRange): string =>
  lineHash(range.start, range.end);

/** The shareable address of a file, with the selected lines if any. */
export function shareUrl(
  origin: string,
  pathname: string,
  search: string,
  range: LineRange | null,
): string {
  return `${origin}${pathname}${search}${range ? hashFor(range) : ""}`;
}
