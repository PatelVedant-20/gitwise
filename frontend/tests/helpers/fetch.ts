import { vi } from "vitest";

type Reply = {
  status?: number;
  body?: unknown;
  headers?: Record<string, string>;
  raw?: string;
};

export function reply({ status = 200, body, headers, raw }: Reply): Response {
  const text = raw ?? (body === undefined ? null : JSON.stringify(body));
  return new Response(status === 204 ? null : text, {
    status,
    headers: {
      ...(text !== null && raw === undefined
        ? { "Content-Type": "application/json" }
        : {}),
      ...headers,
    },
  });
}

export function errorBody(code: string, message: string) {
  return { error: { code, message } };
}

/** Replaces global fetch with a mock that returns the given responses in order. */
export function mockFetch(...replies: (Response | Error | DOMException)[]) {
  const mock = vi.fn<typeof fetch>();
  for (const next of replies) {
    if (next instanceof Response) mock.mockResolvedValueOnce(next);
    else mock.mockRejectedValueOnce(next);
  }
  vi.stubGlobal("fetch", mock);
  return mock;
}

export function lastRequest(mock: ReturnType<typeof mockFetch>, index = -1) {
  const calls = mock.mock.calls;
  const [input, init] = calls.at(index) ?? [];
  return {
    url: String(input),
    init: init ?? {},
    headers: new Headers(init?.headers),
  };
}
