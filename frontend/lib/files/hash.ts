export type LineRange = { start: number; end: number };

/** Reads `#L12` or `#L8-L13` (also `#L8-13`). Anything else, or a reversed range, is no range. */
export function parseLineHash(hash: string): LineRange | null {
  const match = /^#?L(\d{1,9})(?:-L?(\d{1,9}))?$/.exec(hash);
  if (!match) return null;
  const start = Number(match[1]);
  const end = match[2] === undefined ? start : Number(match[2]);
  if (start < 1 || end < start) return null;
  return { start, end };
}

/** Keeps the range inside a file of `total` lines; null if it starts past the end. */
export function clampRange(
  range: LineRange | null,
  total: number,
): LineRange | null {
  if (!range || range.start > total) return null;
  return { start: range.start, end: Math.min(range.end, total) };
}

/** `?path=` for a file, safe for any characters in the path. */
export function filePageHref(repoId: number, path: string): string {
  return `/repos/${repoId}/files?path=${encodeURIComponent(path)}`;
}
