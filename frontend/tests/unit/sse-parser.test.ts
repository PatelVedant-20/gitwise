import { describe, expect, it } from "vitest";
import { SseParser } from "@/lib/sse/parser";

const parse = (...chunks: string[]) => {
  const parser = new SseParser();
  return chunks.flatMap((chunk) => parser.push(chunk));
};

describe("SseParser", () => {
  it("reads a named event with data", () => {
    expect(parse('event: progress\ndata: {"a":1}\n\n')).toEqual([
      { event: "progress", data: '{"a":1}' },
    ]);
  });

  it("calls an unnamed event message", () => {
    expect(parse("data: hi\n\n")).toEqual([{ event: "message", data: "hi" }]);
  });

  it("joins several data lines with newlines", () => {
    expect(parse("data: one\ndata: two\ndata:\ndata: four\n\n")).toEqual([
      { event: "message", data: "one\ntwo\n\nfour" },
    ]);
  });

  it("keeps only one leading space of the value", () => {
    expect(parse("data:  two spaces\n\ndata:none\n\n")).toEqual([
      { event: "message", data: " two spaces" },
      { event: "message", data: "none" },
    ]);
  });

  it("ignores comments such as heartbeats", () => {
    expect(parse(": heartbeat\n\n: another\ndata: x\n\n")).toEqual([
      { event: "message", data: "x" },
    ]);
  });

  it("does not dispatch an event that has no data", () => {
    expect(parse("event: ping\n\n")).toEqual([]);
    // The name does not leak into the next event.
    expect(parse("event: ping\n\ndata: x\n\n")).toEqual([
      { event: "message", data: "x" },
    ]);
  });

  it("handles LF, CRLF and CR line endings", () => {
    const expected = [{ event: "message", data: "a" }];
    expect(parse("data: a\n\n")).toEqual(expected);
    expect(parse("data: a\r\n\r\n")).toEqual(expected);
    expect(parse("data: a\r\r")).toEqual(expected);
  });

  it("handles a CRLF split between two chunks", () => {
    expect(parse("data: a\r", "\n\r", "\n")).toEqual([
      { event: "message", data: "a" },
    ]);
  });

  it("gives the same events however the text is cut, even one character at a time", () => {
    const text =
      'event: progress\ndata: {"stage":"parsing","progress":10}\n\n: heartbeat\n\n' +
      'event: progress\r\ndata: {"stage":"done","progress":100}\r\n\r\n';
    const whole = parse(text);
    expect(whole).toHaveLength(2);
    expect(parse(...text.split(""))).toEqual(whole);
    for (let cut = 1; cut < text.length; cut++) {
      expect(parse(text.slice(0, cut), text.slice(cut))).toEqual(whole);
    }
  });

  it("waits for the blank line before dispatching", () => {
    const parser = new SseParser();
    expect(parser.push("data: partial\n")).toEqual([]);
    expect(parser.push("")).toEqual([]);
    expect(parser.push("\n")).toEqual([{ event: "message", data: "partial" }]);
  });

  it("drops an event left unfinished when the stream ends", () => {
    expect(parse("data: one\n\ndata: unfinished")).toEqual([
      { event: "message", data: "one" },
    ]);
  });

  it("strips a byte order mark at the start", () => {
    expect(parse("\uFEFFdata: x\n\n")).toEqual([
      { event: "message", data: "x" },
    ]);
  });

  it("keeps the last id", () => {
    expect(parse("id: 7\ndata: x\n\n")).toEqual([
      { event: "message", data: "x", id: "7" },
    ]);
  });

  it("ignores unknown fields", () => {
    expect(parse("retry: 3000\nfoo: bar\ndata: x\n\n")).toEqual([
      { event: "message", data: "x" },
    ]);
  });
});
