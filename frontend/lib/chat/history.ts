import type { ChatMessage } from "@/lib/api/types";

export type Exchange = {
  key: number;
  question: ChatMessage | null;
  answer: ChatMessage | null;
};

/**
 * Groups saved messages into question and answer pairs, oldest first. A question with no
 * answer (the answer failed, or was stopped before it was saved) keeps `answer: null`, and an
 * answer with no question before it is shown on its own rather than dropped.
 */
export function pairMessages(messages: readonly ChatMessage[]): Exchange[] {
  const exchanges: Exchange[] = [];
  for (const message of messages) {
    const last = exchanges.at(-1);
    if (message.role === "user") {
      exchanges.push({ key: message.id, question: message, answer: null });
    } else if (last && last.question && !last.answer) {
      last.answer = message;
    } else {
      exchanges.push({ key: message.id, question: null, answer: message });
    }
  }
  return exchanges;
}

/** What a screen reader hears when an answer ends. Nothing while it is still arriving. */
export function completionAnnouncement(
  status: "idle" | "sending" | "streaming" | "done" | "error" | "stopped",
  citationCount: number,
): string {
  if (status === "done") {
    if (citationCount === 0) return "Answer complete.";
    return `Answer complete. ${citationCount} ${citationCount === 1 ? "citation" : "citations"} verified.`;
  }
  if (status === "stopped") return "Answer stopped.";
  return "";
}
