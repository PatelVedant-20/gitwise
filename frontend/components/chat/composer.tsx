"use client";

import {
  useId,
  type FormEvent,
  type KeyboardEvent,
  type RefObject,
} from "react";
import { Button } from "@/components/ui/button";

export const MAX_MESSAGE_CHARS = 4000;
const COUNTER_FROM = 3500;

type Props = {
  value: string;
  onChange: (value: string) => void;
  /** Returns true if the question was sent, so the box can be cleared. */
  onSend: (message: string) => boolean;
  onStop: () => void;
  busy: boolean;
  inputRef: RefObject<HTMLTextAreaElement | null>;
};

/**
 * The question box. Enter sends and Shift+Enter adds a line. While an answer is coming, the
 * same button becomes Stop, so keyboard focus stays where it was.
 */
export function Composer({
  value,
  onChange,
  onSend,
  onStop,
  busy,
  inputRef,
}: Props) {
  const hintId = useId();
  const counterId = useId();
  const trimmed = value.trim();
  const empty = trimmed.length === 0;

  function submit(event?: FormEvent) {
    event?.preventDefault();
    if (busy) return;
    if (empty) {
      inputRef.current?.focus();
      return;
    }
    if (onSend(trimmed)) onChange("");
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (
      event.key !== "Enter" ||
      event.shiftKey ||
      event.nativeEvent.isComposing
    )
      return;
    event.preventDefault();
    submit();
  }

  return (
    <form onSubmit={submit} className="border-t border-rule pt-6">
      <div className="flex items-start gap-3">
        <div className="flex-1">
          <label htmlFor={`${hintId}-input`} className="sr-only">
            Ask about this repo
          </label>
          <textarea
            id={`${hintId}-input`}
            ref={inputRef}
            rows={2}
            maxLength={MAX_MESSAGE_CHARS}
            value={value}
            onChange={(event) => onChange(event.target.value)}
            onKeyDown={onKeyDown}
            placeholder="Ask about this repo"
            aria-describedby={`${hintId} ${counterId}`}
            className="min-h-11 w-full resize-y rounded-control border border-control bg-paper px-3 py-2.5 text-[15px] text-ink"
          />
        </div>
        {busy ? (
          <Button
            type="button"
            size="form"
            variant="secondary"
            onClick={onStop}
          >
            Stop
          </Button>
        ) : (
          <Button type="submit" size="form">
            Send
          </Button>
        )}
      </div>
      <p id={hintId} className="mt-3 text-sm text-muted">
        Answers use only retrieved code. Citations outside it are removed. Enter
        sends, Shift+Enter adds a line.
      </p>
      <p id={counterId} className="mt-1 text-sm text-muted">
        {value.length >= COUNTER_FROM
          ? `${value.length} of ${MAX_MESSAGE_CHARS} characters`
          : null}
      </p>
    </form>
  );
}
