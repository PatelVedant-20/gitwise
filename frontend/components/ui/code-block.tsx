import { cn } from "@/lib/utils";

export type LineRange = { start: number; end: number };

type CodeBlockProps = {
  code: string;
  /** Names the scrollable region for assistive technology, for example "app/service.py". */
  label: string;
  /** Number of the first line. Defaults to 1. */
  startLine?: number;
  /** Lines to mark as cited, using the same numbering as the lines shown. */
  highlight?: LineRange;
  className?: string;
};

function describeRange({ start, end }: LineRange) {
  return start === end
    ? `Cited line ${start}: `
    : `Cited lines ${start} to ${end}: `;
}

export function CodeBlock({
  code,
  label,
  startLine = 1,
  highlight,
  className,
}: CodeBlockProps) {
  const lines = code.split("\n");

  return (
    <div
      role="region"
      aria-label={label}
      tabIndex={0}
      className={cn(
        "overflow-x-auto rounded-control border border-rule bg-code py-3 text-[13px] leading-6",
        className,
      )}
    >
      <pre className="w-max min-w-full">
        <code>
          {lines.map((text, index) => {
            const number = startLine + index;
            const cited =
              highlight !== undefined &&
              number >= highlight.start &&
              number <= highlight.end;
            return (
              <span
                key={number}
                data-cited={cited || undefined}
                className={cn(
                  "flex border-l-[3px] border-transparent",
                  cited && "border-ink bg-marker",
                )}
              >
                <span
                  aria-hidden="true"
                  className="w-12 shrink-0 select-none pr-3 text-right text-muted"
                >
                  {number}
                </span>
                <span className="whitespace-pre pr-4">
                  {highlight !== undefined && number === highlight.start ? (
                    <span className="sr-only">{describeRange(highlight)}</span>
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
