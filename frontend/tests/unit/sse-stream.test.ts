import { afterEach, describe, expect, it, vi } from "vitest";
import { configureApi } from "@/lib/api/client";
import { ApiError } from "@/lib/api/error";
import { openEventStream, readEvents } from "@/lib/sse/stream";
import { errorBody, mockFetch, reply } from "../helpers/fetch";

const encoder = new TextEncoder();

function streamOf(
  chunks: (string | Uint8Array)[],
  { error }: { error?: Error } = {},
) {
  let index = 0;
  return new ReadableStream<Uint8Array>({
    pull(controller) {
      if (index < chunks.length) {
        const chunk = chunks[index++];
        controller.enqueue(
          typeof chunk === "string" ? encoder.encode(chunk) : chunk,
        );
      } else if (error) {
        controller.error(error);
      } else {
        controller.close();
      }
    },
  });
}

const response = (body: ReadableStream<Uint8Array>) =>
  new Response(body, { headers: { "Content-Type": "text/event-stream" } });

async function collect(
  source: AsyncGenerator<{ event: string; data: string }>,
) {
  const out: { event: string; data: string }[] = [];
  for await (const event of source) out.push(event);
  return out;
}

afterEach(() => {
  vi.unstubAllGlobals();
  configureApi({ getToken: () => null });
});

describe("readEvents", () => {
  it("reads events that span chunk boundaries", async () => {
    const events = await collect(
      readEvents(
        response(
          streamOf([
            "event: progress\nda",
            'ta: {"n":1}\n',
            "\nevent: progress\ndata: 2\n\n",
          ]),
        ),
      ),
    );
    expect(events).toEqual([
      { event: "progress", data: '{"n":1}' },
      { event: "progress", data: "2" },
    ]);
  });

  it("decodes a multi-byte character cut across chunks", async () => {
    const bytes = encoder.encode("data: caf\u00e9 \u2713\n\n");
    const cut = bytes.indexOf(0xc3) + 1; // Inside the two bytes of "é".
    const events = await collect(
      readEvents(response(streamOf([bytes.slice(0, cut), bytes.slice(cut)]))),
    );
    expect(events).toEqual([{ event: "message", data: "caf\u00e9 \u2713" }]);
  });

  it("ends quietly when the body is empty or missing", async () => {
    expect(await collect(readEvents(new Response(null)))).toEqual([]);
    expect(await collect(readEvents(response(streamOf([]))))).toEqual([]);
  });

  it("stops without an error when aborted while waiting", async () => {
    const controller = new AbortController();
    const never = new ReadableStream<Uint8Array>({ start() {} });
    const source = readEvents(response(never), controller.signal);
    const pending = collect(source);
    controller.abort();
    expect(await pending).toEqual([]);
  });

  it("passes a real read error through", async () => {
    const failing = streamOf(["data: a\n\n"], {
      error: new Error("connection reset"),
    });
    const source = readEvents(response(failing));
    await expect(collect(source)).rejects.toThrow("connection reset");
  });
});

describe("openEventStream", () => {
  it("sends the bearer token and asks for an event stream", async () => {
    configureApi({ getToken: () => "tok" });
    const fetchMock = mockFetch(response(streamOf(["data: x\n\n"])));
    const events = await collect(
      await openEventStream("/api/v1/jobs/5/events"),
    );
    expect(events).toEqual([{ event: "message", data: "x" }]);

    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toContain("/api/v1/jobs/5/events");
    const headers = new Headers(init?.headers);
    expect(headers.get("Authorization")).toBe("Bearer tok");
    expect(headers.get("Accept")).toBe("text/event-stream");
  });

  it("can POST a JSON body, as the chat does", async () => {
    configureApi({ getToken: () => "tok" });
    const fetchMock = mockFetch(response(streamOf(["data: x\n\n"])));
    await collect(
      await openEventStream("/api/v1/repos/3/chat", undefined, {
        method: "POST",
        json: { message: "hi" },
      }),
    );
    const [, init] = fetchMock.mock.calls[0];
    expect(init?.method).toBe("POST");
    expect(init?.body).toBe(JSON.stringify({ message: "hi" }));
    const headers = new Headers(init?.headers);
    expect(headers.get("Content-Type")).toBe("application/json");
    expect(headers.get("Accept")).toBe("text/event-stream");
  });

  it("refreshes an expired token once and reconnects", async () => {
    const refresh = vi.fn().mockResolvedValue("fresh");
    configureApi({ getToken: () => "old", refreshToken: refresh });
    const fetchMock = mockFetch(
      reply({ status: 401, body: errorBody("unauthorized", "Expired") }),
      response(streamOf(["data: y\n\n"])),
    );
    expect(
      await collect(await openEventStream("/api/v1/jobs/5/events")),
    ).toHaveLength(1);
    expect(refresh).toHaveBeenCalledOnce();
    expect(
      new Headers(fetchMock.mock.calls[1][1]?.headers).get("Authorization"),
    ).toBe("Bearer fresh");
  });

  it("throws the API error for a refused stream, with Retry-After for a 429", async () => {
    mockFetch(
      reply({
        status: 429,
        body: errorBody("rate_limited", "Slow down"),
        headers: { "Retry-After": "12" },
      }),
    );
    const failure = await openEventStream("/api/v1/jobs/5/events").catch(
      (e: unknown) => e,
    );
    expect(failure).toBeInstanceOf(ApiError);
    expect((failure as ApiError).retryAfterSeconds).toBe(12);
  });
});
