import type { SseEvent } from "@/lib/sse/parser";

export type ChatCitation = {
  path: string;
  start_line: number;
  end_line: number;
};

export type ChatEvent =
  | { type: "token"; text: string }
  | { type: "citations"; citations: ChatCitation[] }
  | {
      type: "done";
      sessionId: number;
      messageId: number;
      content: string;
      model: string;
    }
  | { type: "error"; code: string; message: string };

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

function isCitation(value: unknown): value is ChatCitation {
  return (
    isRecord(value) &&
    typeof value.path === "string" &&
    Number.isInteger(value.start_line) &&
    Number.isInteger(value.end_line)
  );
}

/** Reads one server-sent event of the chat stream. Anything unexpected becomes null. */
export function parseChatEvent(raw: SseEvent): ChatEvent | null {
  let data: unknown;
  try {
    data = JSON.parse(raw.data);
  } catch {
    return null;
  }
  if (!isRecord(data)) return null;

  switch (raw.event) {
    case "token":
      return typeof data.text === "string"
        ? { type: "token", text: data.text }
        : null;
    case "citations":
      return Array.isArray(data.citations) && data.citations.every(isCitation)
        ? { type: "citations", citations: data.citations }
        : null;
    case "done":
      return typeof data.content === "string" &&
        Number.isInteger(data.session_id) &&
        Number.isInteger(data.message_id)
        ? {
            type: "done",
            sessionId: data.session_id as number,
            messageId: data.message_id as number,
            content: data.content,
            model: typeof data.model === "string" ? data.model : "",
          }
        : null;
    case "error":
      return typeof data.code === "string"
        ? {
            type: "error",
            code: data.code,
            message: typeof data.message === "string" ? data.message : "",
          }
        : null;
    default:
      return null;
  }
}
