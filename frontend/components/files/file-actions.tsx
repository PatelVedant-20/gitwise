"use client";

import { useEffect, useId, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { describeLines, shortLines } from "@/lib/chat/citations";
import type { LineRange } from "@/lib/files/hash";
import { parseLineInput, shareUrl } from "@/lib/files/lines";

type Props = {
  range: LineRange | null;
  totalLines: number;
  onSelectRange: (range: LineRange | null) => void;
  explain: { ask: () => void; loading: boolean; done: boolean };
};

type CopyState = "idle" | "copied" | "failed";

/** Copy link, a keyboard-friendly "lines" box, and the Explain button for the open file. */
export function FileActions({
  range,
  totalLines,
  onSelectRange,
  explain,
}: Props) {
  const [copied, setCopied] = useState<{ state: CopyState; key: string }>({
    state: "idle",
    key: "",
  });
  const [fallback, setFallback] = useState("");
  const [lines, setLines] = useState("");
  const [bad, setBad] = useState(false);
  const linesId = useId();
  const timer = useRef(0);
  const fallbackInput = useRef<HTMLInputElement>(null);

  useEffect(() => () => window.clearTimeout(timer.current), []);
  // A new selection makes an old "copied" message untrue, so it only counts for its own range.
  const key = range ? `${range.start}-${range.end}` : "";
  const copy: CopyState = copied.key === key ? copied.state : "idle";
  useEffect(() => {
    if (copy === "failed") fallbackInput.current?.select();
  }, [copy]);

  async function copyLink() {
    const url = shareUrl(
      window.location.origin,
      window.location.pathname,
      window.location.search,
      range,
    );
    try {
      await navigator.clipboard.writeText(url);
      setCopied({ state: "copied", key });
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(
        () => setCopied({ state: "idle", key }),
        4000,
      );
    } catch {
      setFallback(url);
      setCopied({ state: "failed", key });
    }
  }

  function applyLines(event: React.FormEvent) {
    event.preventDefault();
    if (lines.trim() === "") {
      onSelectRange(null);
      setBad(false);
      return;
    }
    const parsed = parseLineInput(lines, totalLines);
    setBad(parsed === null);
    if (parsed) onSelectRange(parsed);
  }

  const target = range ? shortLines(range.start, range.end) : null;

  return (
    <div>
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="secondary" onClick={() => void copyLink()}>
          {target ? `Copy link to ${target}` : "Copy link to file"}
        </Button>
        {explain.done ? null : (
          <Button
            pending={explain.loading}
            pendingLabel="Explaining…"
            onClick={explain.ask}
          >
            Explain file
          </Button>
        )}
        <form onSubmit={applyLines} className="flex items-center gap-2">
          <label htmlFor={linesId} className="text-sm text-muted">
            Lines
          </label>
          <input
            id={linesId}
            value={lines}
            onChange={(event) => setLines(event.target.value)}
            inputMode="text"
            autoComplete="off"
            placeholder="8-13"
            aria-invalid={bad || undefined}
            aria-describedby={bad ? `${linesId}-error` : undefined}
            className="h-11 w-28 rounded-control border border-control bg-paper px-3 font-mono text-sm"
          />
          <Button type="submit" variant="secondary">
            Select
          </Button>
        </form>
      </div>
      {bad ? (
        <p
          id={`${linesId}-error`}
          role="alert"
          className="mt-2 text-sm text-bad"
        >
          Enter a line or range inside this file, such as 12 or 8-13 (the file
          has {totalLines} lines).
        </p>
      ) : null}
      <p role="status" className="mt-2 min-h-5 text-sm text-muted">
        {copy === "copied"
          ? `Link copied${range ? ` to ${describeLines(range.start, range.end)}` : ""}.`
          : null}
      </p>
      {copy === "failed" ? (
        <div className="mt-1">
          <label htmlFor={`${linesId}-url`} className="text-sm text-muted">
            Copying was blocked. Copy this link yourself (Ctrl+C):
          </label>
          <input
            id={`${linesId}-url`}
            ref={fallbackInput}
            readOnly
            value={fallback}
            onFocus={(event) => event.currentTarget.select()}
            className="mt-1 h-11 w-full rounded-control border border-control bg-paper px-3 font-mono text-sm"
          />
        </div>
      ) : null}
    </div>
  );
}
