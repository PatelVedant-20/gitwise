export const EXCERPT_LINE_CAP = 60;

export type Excerpt =
  | {
      kind: "lines";
      code: string;
      start: number;
      end: number;
      shownEnd: number;
      capped: boolean;
    }
  | { kind: "outside"; fileLines: number };

/**
 * The cited lines of a file, with their own numbers. `end` is clamped to the file, and a
 * citation that starts past the end of what was loaded (a truncated file) is "outside".
 * Long ranges are cut at `cap` lines, and `capped` says so.
 */
export function sliceExcerpt(
  content: string,
  start: number,
  end: number,
  cap: number = EXCERPT_LINE_CAP,
): Excerpt {
  const lines = content.split("\n");
  // A trailing newline does not make an extra, empty last line.
  if (lines.length > 1 && lines[lines.length - 1] === "") lines.pop();
  if (start < 1 || start > lines.length)
    return { kind: "outside", fileLines: lines.length };
  const last = Math.min(end, lines.length);
  const shownEnd = Math.min(last, start + cap - 1);
  return {
    kind: "lines",
    code: lines.slice(start - 1, shownEnd).join("\n"),
    start,
    end: last,
    shownEnd,
    capped: shownEnd < last,
  };
}
