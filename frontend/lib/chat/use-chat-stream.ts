"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useReducer, useRef } from "react";
import { queryKeys } from "@/lib/api/endpoints";
import { runChat } from "./run-chat";
import { chatReducer, initialTurn, isBusy, type ChatTurn } from "./state";

type Options = {
  repoId: number;
  /** Continue this conversation. Null starts a new one on the first question. */
  sessionId?: number | null;
  /** Called once an answer is saved, with the conversation it belongs to. */
  onAnswered?: (sessionId: number) => void;
};

/**
 * One question and its streamed answer at a time. `send` ignores a second question while one is
 * out (stop it first), `stop` cancels the request and keeps the partial text, and nothing is
 * ever retried automatically. When the answer is saved the conversation list and that
 * conversation's history are refreshed.
 */
export function useChatStream({
  repoId,
  sessionId = null,
  onAnswered,
}: Options) {
  const client = useQueryClient();
  const [turn, dispatch] = useReducer(chatReducer, {
    ...initialTurn,
    sessionId,
  });
  const controller = useRef<AbortController | null>(null);
  const busy = useRef(false);
  const answered = useRef(onAnswered);

  useEffect(() => {
    answered.current = onAnswered;
  });
  // Leaving the page ends the request, so a hidden stream never keeps reading.
  useEffect(() => () => controller.current?.abort(), []);

  const send = useCallback(
    (message: string): boolean => {
      const question = message.trim();
      if (!question || busy.current) return false;
      busy.current = true;
      const abort = new AbortController();
      controller.current = abort;
      dispatch({ type: "send", question, sessionId: turn.sessionId });

      void runChat({
        repoId,
        sessionId: turn.sessionId,
        message: question,
        signal: abort.signal,
        onEvent: (event) => {
          dispatch({ type: "event", event });
          if (event.type === "done") {
            void client.invalidateQueries({
              queryKey: queryKeys.chatSessions(repoId),
            });
            answered.current?.(event.sessionId);
          }
        },
        onFail: (error) => dispatch({ type: "fail", error }),
      }).finally(() => {
        if (controller.current === abort) controller.current = null;
        busy.current = false;
      });
      return true;
    },
    [client, repoId, turn.sessionId],
  );

  const stop = useCallback(() => {
    if (!controller.current) return;
    controller.current.abort();
    dispatch({ type: "stop" });
  }, []);

  /** Clears the turn, for a new conversation or after switching to another one. */
  const reset = useCallback((next: number | null = null) => {
    controller.current?.abort();
    controller.current = null;
    busy.current = false;
    dispatch({ type: "reset", sessionId: next });
  }, []);

  return {
    turn: turn satisfies ChatTurn,
    busy: isBusy(turn),
    send,
    stop,
    reset,
  };
}
