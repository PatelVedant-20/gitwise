import type { ReactNode } from "react";
import { InlineCode } from "@/components/ui/inline-code";
import { parseBlocks, parseInline } from "@/lib/chat/blocks";
import {
  describeLines,
  parseCitations,
  shortLines,
} from "@/lib/chat/citations";
import { cn } from "@/lib/utils";

export type CitationRef = { path: string; start: number; end: number };

export const citationKey = (c: CitationRef) => `${c.path}:${c.start}-${c.end}`;

type ChipProps = {
  citation: CitationRef;
  active: boolean;
  controls: string;
  onActivate: (citation: CitationRef) => void;
};

const chipBase = "rounded-chip px-1.5 py-0.5 font-mono text-[0.85em]";

/** A checked citation: previews its code on hover and focus, and stays selected on click. */
function Chip({ citation, active, controls, onActivate }: ChipProps) {
  return (
    <button
      type="button"
      // The name starts with the visible text, as WCAG 2.5.3 asks, then says the lines in words.
      aria-label={`${citation.path}:${shortLines(citation.start, citation.end)}, ${describeLines(citation.start, citation.end)}`}
      aria-controls={controls}
      aria-pressed={active}
      onClick={() => onActivate(citation)}
      onMouseEnter={() => onActivate(citation)}
      onFocus={() => onActivate(citation)}
      className={cn(
        chipBase,
        "align-baseline text-ink transition-colors",
        active ? "bg-marker-hover" : "bg-marker hover:bg-marker-hover",
      )}
    >
      {citation.path}:{shortLines(citation.start, citation.end)}
    </button>
  );
}

/** A citation in text that has not been checked yet: shown, but not a control. */
function PendingRef({ citation }: { citation: CitationRef }) {
  return (
    <span className={cn(chipBase, "bg-code text-muted")}>
      {citation.path}:{shortLines(citation.start, citation.end)}
    </span>
  );
}

type InlineProps = {
  text: string;
  /** Checked answers get interactive chips; an answer still streaming gets plain markers. */
  interactive: boolean;
  activeKey: string | null;
  controls: string;
  onActivate: (citation: CitationRef) => void;
};

function Inline({
  text,
  interactive,
  activeKey,
  controls,
  onActivate,
}: InlineProps) {
  const nodes: ReactNode[] = [];
  parseCitations(text).forEach((segment, i) => {
    if (segment.type === "citation") {
      const citation = {
        path: segment.path,
        start: segment.start,
        end: segment.end,
      };
      nodes.push(
        interactive ? (
          <Chip
            key={`c${i}`}
            citation={citation}
            active={activeKey === citationKey(citation)}
            controls={controls}
            onActivate={onActivate}
          />
        ) : (
          <PendingRef key={`c${i}`} citation={citation} />
        ),
      );
      return;
    }
    parseInline(segment.text).forEach((part, j) => {
      const key = `t${i}.${j}`;
      if (part.type === "code")
        nodes.push(<InlineCode key={key}>{part.text}</InlineCode>);
      else if (part.type === "strong")
        nodes.push(<strong key={key}>{part.text}</strong>);
      else nodes.push(<span key={key}>{part.text}</span>);
    });
  });
  return <>{nodes}</>;
}

type AnswerTextProps = Omit<InlineProps, "text"> & {
  text: string;
  className?: string;
};

/** An answer as paragraphs, lists and code blocks, with its citations as chips. */
export function AnswerText({ text, className, ...inline }: AnswerTextProps) {
  return (
    <div className={cn("space-y-4 text-lg leading-8", className)}>
      {parseBlocks(text).map((block, i) => {
        if (block.type === "code") {
          return (
            <pre
              key={i}
              tabIndex={0}
              aria-label={block.language ? `${block.language} code` : "Code"}
              className="overflow-x-auto rounded-control border border-rule bg-code px-4 py-3 font-mono text-[13px] leading-6"
            >
              <code>{block.code}</code>
            </pre>
          );
        }
        if (block.type === "list") {
          const Tag = block.ordered ? "ol" : "ul";
          return (
            <Tag
              key={i}
              role="list"
              className={cn(
                "space-y-2 pl-6",
                block.ordered ? "list-decimal" : "list-disc",
              )}
            >
              {block.items.map((item, j) => (
                <li key={j}>
                  <Inline text={item} {...inline} />
                </li>
              ))}
            </Tag>
          );
        }
        return (
          <p key={i}>
            <Inline text={block.text} {...inline} />
          </p>
        );
      })}
    </div>
  );
}
