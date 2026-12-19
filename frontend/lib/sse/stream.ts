import { apiFetch, type RequestOptions } from "@/lib/api/client";
import { SseParser, type SseEvent } from "./parser";

/** Reads a streaming response and yields each event as it completes. Stops on abort. */
export async function* readEvents(
  response: Response,
  signal?: AbortSignal,
): AsyncGenerator<SseEvent, void, void> {
  const body = response.body;
  if (!body) return;
  const reader = body.getReader();
  const decoder = new TextDecoder("utf-8");
  const parser = new SseParser();
  const stop = () => void reader.cancel().catch(() => undefined);
  signal?.addEventListener("abort", stop, { once: true });
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      for (const event of parser.push(
        decoder.decode(value, { stream: true }),
      )) {
        yield event;
      }
    }
    // Flush a multi-byte character cut at the very end. An unfinished event is dropped.
    for (const event of parser.push(decoder.decode())) yield event;
  } catch (error) {
    // Cancelling the reader on abort makes read() reject or end; that is not an error.
    if (!signal?.aborted) throw error;
  } finally {
    signal?.removeEventListener("abort", stop);
    reader.releaseLock();
  }
}

/**
 * Opens an authenticated event stream through the API client, so the bearer token is sent
 * and an expired one is refreshed. `EventSource` cannot send headers, hence fetch.
 */
export async function openEventStream(
  path: string,
  signal?: AbortSignal,
  init: Omit<RequestOptions, "signal"> = {},
): Promise<AsyncGenerator<SseEvent, void, void>> {
  const headers = new Headers(init.headers);
  headers.set("Accept", "text/event-stream");
  const response = await apiFetch(path, { ...init, headers, signal });
  return readEvents(response, signal);
}
