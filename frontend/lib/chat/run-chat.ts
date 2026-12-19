import { ApiError } from "@/lib/api/error";
import { openEventStream } from "@/lib/sse/stream";
import { parseChatEvent, type ChatEvent } from "./events";
import { chatErrorFromApi, interruptedError, type ChatError } from "./errors";

export type RunChatOptions = {
  repoId: number;
  sessionId: number | null;
  message: string;
  signal: AbortSignal;
  onEvent: (event: ChatEvent) => void;
  onFail: (error: ChatError) => void;
  open?: typeof openEventStream;
};

/**
 * Sends one question and reads the answer stream to its end. There is no retry here and none
 * in the caller: asking again costs quota and can save the question twice, so only the person
 * decides to. The stream ends in `done` or `error`; anything else is reported as interrupted.
 */
export async function runChat({
  repoId,
  sessionId,
  message,
  signal,
  onEvent,
  onFail,
  open = openEventStream,
}: RunChatOptions): Promise<void> {
  let finished = false;
  try {
    const events = await open(`/api/v1/repos/${repoId}/chat`, signal, {
      method: "POST",
      json:
        sessionId === null ? { message } : { session_id: sessionId, message },
    });
    for await (const raw of events) {
      const event = parseChatEvent(raw);
      if (!event) continue;
      onEvent(event);
      if (event.type === "done" || event.type === "error") {
        finished = true;
        return;
      }
    }
  } catch (error) {
    if (signal.aborted) return;
    if (error instanceof ApiError) onFail(chatErrorFromApi(error));
    else onFail(interruptedError);
    return;
  }
  if (!finished && !signal.aborted) onFail(interruptedError);
}
