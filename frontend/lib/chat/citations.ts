/** A part of an answer: plain text, or a reference to lines of a file. */
export type Segment =
  | { type: "text"; text: string }
  | { type: "citation"; path: string; start: number; end: number; raw: string };

/**
 * `[path:L10-L42]`, the form the server saves. A bare `L10` and `L10-42` are read too, because
 * the text on screen while an answer streams is the model's own wording; the saved text that
 * replaces it at the end is always canonical. A bracket that is not clearly a citation
 * (`[1]`, `items[0:5]`, a markdown link) stays plain text.
 */
const CITATION =
  /\[([^\[\]\n:]+?):\s*L(\d{1,9})(?:\s*[-\u2013\u2014]\s*L?(\d{1,9}))?\s*\]/g;

/** Splits text into plain parts and citations, in order. Nothing is dropped or reordered. */
export function parseCitations(text: string): Segment[] {
  const segments: Segment[] = [];
  let last = 0;
  for (const match of text.matchAll(CITATION)) {
    const start = Number(match[2]);
    const end = match[3] === undefined ? start : Number(match[3]);
    const path = match[1].trim().replace(/^\.\//, "").replace(/^`|`$/g, "");
    // A reversed range, line 0 or an empty path is not a citation; leave it as it was written.
    if (!path || start < 1 || end < start) continue;
    if (match.index > last)
      segments.push({ type: "text", text: text.slice(last, match.index) });
    segments.push({ type: "citation", path, start, end, raw: match[0] });
    last = match.index + match[0].length;
  }
  if (last < text.length)
    segments.push({ type: "text", text: text.slice(last) });
  return segments;
}

/** "line 12" for a single line (including `L12-L12`), "lines 10 to 42" for a range. */
export function describeLines(start: number, end: number): string {
  return start === end ? `line ${start}` : `lines ${start} to ${end}`;
}

/** The short form for a chip: "L12" or "L10-L42". */
export function shortLines(start: number, end: number): string {
  return start === end ? `L${start}` : `L${start}-L${end}`;
}

/** The hash the file viewer reads: "#L12" for one line, "#L10-L42" for a range. */
export function lineHash(start: number, end: number): string {
  return start === end ? `#L${start}` : `#L${start}-L${end}`;
}

/** The distinct citations in an answer, in the order they first appear. */
export function uniqueCitations(
  segments: readonly Segment[],
): Extract<Segment, { type: "citation" }>[] {
  const seen = new Set<string>();
  const out: Extract<Segment, { type: "citation" }>[] = [];
  for (const segment of segments) {
    if (segment.type !== "citation") continue;
    const key = `${segment.path}:${segment.start}-${segment.end}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(segment);
  }
  return out;
}
