"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { describeLines } from "@/lib/chat/citations";
import type { LineRange } from "@/lib/files/hash";
import { cn } from "@/lib/utils";

/** Every row has this height, so the visible rows can be worked out from the scroll position. */
export const LINE_HEIGHT = 24;
/** Files up to this long are drawn whole, so find-in-page and screen readers see everything. */
export const WINDOW_FROM = 1500;
const OVERSCAN = 40;
const FALLBACK_VIEWPORT = 640;
/** Rows drawn for the view itself: 100 rows is 2,400px, taller than the 70vh region on any screen. */
const VISIBLE_ROWS = 100;

type Props = {
  code: string;
  label: string;
  highlight: LineRange | null;
  /** Changes when the page should scroll to the highlight again, such as a new file or hash. */
  scrollKey: string;
  /** Called when a line number is clicked. `extend` is true with Shift. */
  onSelectLine?: (line: number, extend: boolean) => void;
};

/**
 * Code with line numbers in a scrolling, focusable region. A file of thousands of lines draws
 * only the lines in view plus a margin, so opening it stays instant.
 */
export function CodeViewer({
  code,
  label,
  highlight,
  scrollKey,
  onSelectLine,
}: Props) {
  const lines = useMemo(() => code.split("\n"), [code]);
  const windowed = lines.length > WINDOW_FROM;
  const region = useRef<HTMLDivElement>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const frame = useRef(0);

  // Show the highlighted lines a third of the way down, so some context sits above them.
  useEffect(() => {
    const el = region.current;
    if (!el || !highlight) {
      if (el) el.scrollTop = 0;
      return;
    }
    const viewport = el.clientHeight || FALLBACK_VIEWPORT;
    // Lines already in view stay put, so clicking a line number does not make the page jump.
    const top = (highlight.start - 1) * LINE_HEIGHT;
    if (top >= el.scrollTop && top + LINE_HEIGHT <= el.scrollTop + viewport)
      return;
    el.scrollTop = Math.max(
      0,
      (highlight.start - 1) * LINE_HEIGHT - viewport / 3,
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only when the target changes
  }, [scrollKey]);

  useEffect(() => () => cancelAnimationFrame(frame.current), []);

  const first = windowed
    ? Math.max(0, Math.floor(scrollTop / LINE_HEIGHT) - OVERSCAN)
    : 0;
  const last = windowed
    ? Math.min(lines.length, first + VISIBLE_ROWS + 2 * OVERSCAN)
    : lines.length;
  const gutter = String(lines.length).length;

  return (
    <div
      ref={region}
      role="region"
      aria-label={label}
      tabIndex={0}
      onScroll={(event) => {
        if (!windowed) return;
        const top = event.currentTarget.scrollTop;
        cancelAnimationFrame(frame.current);
        frame.current = requestAnimationFrame(() => setScrollTop(top));
      }}
      className="max-h-[70vh] overflow-auto rounded-control border border-rule bg-code py-3 text-[13px]"
    >
      <pre className="w-max min-w-full">
        <code className="block" style={{ height: lines.length * LINE_HEIGHT }}>
          <span
            aria-hidden="true"
            className="block"
            style={{ height: first * LINE_HEIGHT }}
          />
          {lines.slice(first, last).map((text, offset) => {
            const number = first + offset + 1;
            const cited =
              highlight !== null &&
              number >= highlight.start &&
              number <= highlight.end;
            return (
              <span
                key={number}
                data-line={number}
                data-cited={cited || undefined}
                style={{ height: LINE_HEIGHT }}
                className={cn(
                  "flex items-center border-l-[3px] border-transparent",
                  cited && "border-ink bg-marker",
                )}
              >
                <span
                  aria-hidden="true"
                  style={{ minWidth: `${gutter + 2}ch` }}
                  onClick={
                    onSelectLine
                      ? (event) => onSelectLine(number, event.shiftKey)
                      : undefined
                  }
                  className={cn(
                    "shrink-0 select-none pr-3 text-right text-muted",
                    onSelectLine && "cursor-pointer hover:text-ink",
                  )}
                >
                  {number}
                </span>
                <span className="whitespace-pre pr-4">
                  {highlight && number === highlight.start ? (
                    <span className="sr-only">
                      Cited {describeLines(highlight.start, highlight.end)}
                      :{" "}
                    </span>
                  ) : null}
                  {text}
                </span>
              </span>
            );
          })}
        </code>
      </pre>
    </div>
  );
}
