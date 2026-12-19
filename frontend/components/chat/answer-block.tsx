"use client";

import { useId, useMemo, useState } from "react";
import { StatusDot } from "@/components/ui/status-dot";
import { parseCitations, uniqueCitations } from "@/lib/chat/citations";
import { AnswerText, citationKey, type CitationRef } from "./answer-text";
import { CitationExcerpt } from "./citation-excerpt";

type Props = {
  repoId: number;
  text: string;
  /** True once the server has checked the citations: saved history, or a finished answer. */
  checked: boolean;
};

/** One answer: its text with citation chips, the selected excerpt, and the verified line. */
export function AnswerBlock({ repoId, text, checked }: Props) {
  const excerptId = useId();
  const [chosen, setChosen] = useState<CitationRef | null>(null);
  const citations = useMemo(
    () => uniqueCitations(parseCitations(text)),
    [text],
  );

  // The chosen reference counts only while it is still in the answer. The first one is the default.
  const selected = checked
    ? (citations.find(
        (c) => chosen && citationKey(c) === citationKey(chosen),
      ) ??
      citations[0] ??
      null)
    : null;

  return (
    <div>
      <AnswerText
        text={text}
        interactive={checked}
        activeKey={selected ? citationKey(selected) : null}
        controls={excerptId}
        onActivate={setChosen}
      />
      {selected ? (
        <CitationExcerpt id={excerptId} repoId={repoId} citation={selected} />
      ) : null}
      {checked && citations.length > 0 ? (
        <p className="mt-4 text-sm text-muted">
          <StatusDot tone="ok">
            {citations.length}{" "}
            {citations.length === 1 ? "citation" : "citations"} verified against
            retrieved code
          </StatusDot>
        </p>
      ) : null}
    </div>
  );
}
