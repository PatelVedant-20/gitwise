/** One dispatched server-sent event. `event` is "message" when the stream names none. */
export type SseEvent = { event: string; data: string; id?: string };

/**
 * Incremental parser for a `text/event-stream` body, following the WHATWG rules: lines end
 * in LF, CR or CRLF, a blank line dispatches the event, lines starting with ":" are comments
 * (heartbeats), and `data:` lines of one event are joined with newlines. Text can be cut at
 * any byte, so `push` keeps whatever is unfinished until the next chunk arrives.
 */
export class SseParser {
  private buffer = "";
  private event = "";
  private data: string[] = [];
  private id: string | undefined;
  private started = false;
  /** A chunk that ended in CR: a following LF belongs to the same line break. */
  private skipLf = false;

  push(chunk: string): SseEvent[] {
    let text = chunk;
    if (!this.started && text.length > 0) {
      this.started = true;
      if (text.charCodeAt(0) === 0xfeff) text = text.slice(1);
    }
    if (this.skipLf && text.length > 0) {
      if (text.startsWith("\n")) text = text.slice(1);
      this.skipLf = false;
    }

    this.buffer += text;
    const events: SseEvent[] = [];
    let start = 0;
    for (let i = 0; i < this.buffer.length; i++) {
      const char = this.buffer[i];
      if (char !== "\n" && char !== "\r") continue;
      const line = this.buffer.slice(start, i);
      if (char === "\r") {
        if (this.buffer[i + 1] === "\n") i++;
        else if (i + 1 === this.buffer.length) this.skipLf = true;
      }
      start = i + 1;
      const dispatched = this.line(line);
      if (dispatched) events.push(dispatched);
    }
    this.buffer = this.buffer.slice(start);
    return events;
  }

  private line(line: string): SseEvent | null {
    if (line === "") return this.dispatch();
    if (line.startsWith(":")) return null;
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);

    if (field === "event") this.event = value;
    else if (field === "data") this.data.push(value);
    else if (field === "id" && !value.includes("\0")) this.id = value;
    return null;
  }

  private dispatch(): SseEvent | null {
    if (this.data.length === 0) {
      this.event = "";
      return null;
    }
    const event: SseEvent = {
      event: this.event || "message",
      data: this.data.join("\n"),
      ...(this.id === undefined ? {} : { id: this.id }),
    };
    this.event = "";
    this.data = [];
    return event;
  }
}
