import type { ChatCitation, ChatEvent } from "./events";
import { chatErrorFromCode, type ChatError } from "./errors";

export type ChatStatus =
  "idle" | "sending" | "streaming" | "done" | "error" | "stopped";

export type ChatTurn = {
  status: ChatStatus;
  /** The question being answered, so a failure can show it again. */
  question: string;
  /** The answer so far. Once done, the saved text, which replaces what was streamed. */
  text: string;
  citations: ChatCitation[];
  sessionId: number | null;
  messageId: number | null;
  error: ChatError | null;
};

export const initialTurn: ChatTurn = {
  status: "idle",
  question: "",
  text: "",
  citations: [],
  sessionId: null,
  messageId: null,
  error: null,
};

export type ChatAction =
  | { type: "send"; question: string; sessionId: number | null }
  | { type: "event"; event: ChatEvent }
  | { type: "fail"; error: ChatError }
  | { type: "stop" }
  | { type: "reset"; sessionId?: number | null };

/** True while a question is out: a second one must wait, or be stopped first. */
export const isBusy = (turn: ChatTurn): boolean =>
  turn.status === "sending" || turn.status === "streaming";

export function chatReducer(turn: ChatTurn, action: ChatAction): ChatTurn {
  switch (action.type) {
    case "send":
      return {
        ...initialTurn,
        status: "sending",
        question: action.question,
        sessionId: action.sessionId,
      };

    case "event": {
      if (!isBusy(turn)) return turn; // A late event after stop or failure is ignored.
      const event = action.event;
      switch (event.type) {
        case "token":
          return { ...turn, status: "streaming", text: turn.text + event.text };
        case "citations":
          return { ...turn, status: "streaming", citations: event.citations };
        case "done":
          // The saved text has its citations checked, so it replaces what was streamed.
          return {
            ...turn,
            status: "done",
            text: event.content,
            sessionId: event.sessionId,
            messageId: event.messageId,
          };
        case "error":
          // Switch on the code; the server's wording is not shown.
          return {
            ...turn,
            status: "error",
            error: chatErrorFromCode(event.code),
          };
      }
      return turn;
    }

    case "fail":
      return isBusy(turn)
        ? { ...turn, status: "error", error: action.error }
        : turn;

    case "stop":
      return isBusy(turn) ? { ...turn, status: "stopped" } : turn;

    case "reset":
      return { ...initialTurn, sessionId: action.sessionId ?? null };
  }
}
