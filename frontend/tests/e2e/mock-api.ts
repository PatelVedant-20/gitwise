import type { Page, Route } from "@playwright/test";
import * as data from "./data";
import { E2E_ORIGIN } from "./env";

export type Call = {
  method: string;
  path: string;
  query: URLSearchParams;
  body: unknown;
};

export type Overrides = {
  /** Return a response for a request, or undefined to use the default. */
  handle?: (
    call: Call,
  ) =>
    | { status?: number; json?: unknown; headers?: Record<string, string> }
    | undefined;
  /** Text sent for a chat question: the streamed answer. */
  answer?: string;
};

const CORS = {
  "Access-Control-Allow-Origin": E2E_ORIGIN,
  "Access-Control-Allow-Headers": "authorization,content-type,accept",
  "Access-Control-Allow-Methods": "GET,POST,DELETE,OPTIONS",
  "Access-Control-Allow-Credentials": "true",
  "Access-Control-Expose-Headers": "Retry-After,X-Request-ID",
};

const FINAL =
  "An order total is computed in `order_total`. It sums each item's price times quantity [app/service.py:L8-L13].";

function sse(events: [string, unknown][]): string {
  return events
    .map(
      ([name, payload]) =>
        `event: ${name}\ndata: ${JSON.stringify(payload)}\n\n`,
    )
    .join("");
}

function defaults(
  call: Call,
  overrides: Overrides,
): { status?: number; json?: unknown; body?: string; type?: string } {
  const { method, path, query } = call;
  if (method === "GET" && path === "/api/v1/me")
    return {
      json: { id: 1, github_id: 424242, login: "vedant", avatar_url: null },
    };
  if (method === "GET" && path === "/api/v1/repos") {
    return { json: { items: [data.repo()], total: 1, limit: 50, offset: 0 } };
  }
  if (method === "POST" && path === "/api/v1/repos") {
    return {
      status: 202,
      json: {
        job_id: 70,
        repo_id: 7,
        repo: data.repo({ id: 7, owner: "pallets", name: "flask" }),
      },
    };
  }
  if (path === "/api/v1/repos/3") return { json: data.repo() };
  if (path === "/api/v1/repos/7")
    return { json: data.repo({ id: 7, owner: "pallets", name: "flask" }) };
  if (path.endsWith("/summary")) return { json: data.summary };
  if (path.endsWith("/architecture")) return { json: data.architecture };
  if (path.endsWith("/tree")) return { json: data.tree };
  if (path.endsWith("/graph")) return { json: data.graph };
  if (path.endsWith("/analysis")) {
    return method === "POST"
      ? {
          status: 202,
          json: {
            repo_id: 3,
            run: { state: "running", started_at: new Date().toISOString() },
          },
        }
      : { json: data.analysis };
  }
  if (path.endsWith("/files")) {
    const p = query.get("path") ?? "";
    return {
      json: {
        path: p,
        language: "python",
        loc: 19,
        content: data.SERVICE_PY,
        truncated: false,
        complexity: null,
        churn: null,
      },
    };
  }
  if (path.endsWith("/explain")) {
    return {
      json: {
        path: "app/service.py",
        explanation: "This module prices an order with `order_total`.",
        model: "m",
        cached: false,
        generated_at: null,
      },
    };
  }
  if (path.endsWith("/chat/sessions")) return { json: data.sessions };
  if (/\/chat\/sessions\/\d+\/messages$/.test(path))
    return { json: data.history };
  if (method === "POST" && path.endsWith("/chat")) {
    const text = overrides.answer ?? FINAL;
    return {
      type: "text/event-stream",
      body: sse([
        [
          "token",
          { text: "An order total is computed in [app/service.py:L8-L99] " },
        ],
        [
          "citations",
          {
            citations: [
              { path: "app/service.py", start_line: 8, end_line: 13 },
            ],
          },
        ],
        [
          "done",
          {
            session_id: 8,
            message_id: 20,
            content: text,
            model: "m",
            tokens_in: 1,
            tokens_out: 1,
          },
        ],
      ]),
    };
  }
  if (path.endsWith("/events")) {
    return {
      type: "text/event-stream",
      body: sse([
        [
          "progress",
          { stage: "done", progress: 100, error_code: null, error: null },
        ],
      ]),
    };
  }
  return {
    status: 404,
    json: { error: { code: "not_found", message: "Not found." } },
  };
}

/**
 * Answers every request the app makes to the API. Returns the list of requests so a test can
 * check what was sent. No request leaves the machine.
 */
export async function mockApi(
  page: Page,
  overrides: Overrides = {},
): Promise<Call[]> {
  const calls: Call[] = [];
  await page.route("http://api.test/**", async (route: Route) => {
    const request = route.request();
    if (request.method() === "OPTIONS")
      return route.fulfill({ status: 204, headers: CORS });
    const url = new URL(request.url());
    let body: unknown = null;
    try {
      body = request.postDataJSON();
    } catch {
      body = null;
    }
    const call: Call = {
      method: request.method(),
      path: url.pathname,
      query: url.searchParams,
      body,
    };
    calls.push(call);
    const custom = overrides.handle?.(call);
    if (custom) {
      return route.fulfill({
        status: custom.status ?? 200,
        headers: {
          ...CORS,
          "Content-Type": "application/json",
          ...custom.headers,
        },
        body: JSON.stringify(custom.json ?? {}),
      });
    }
    const out = defaults(call, overrides);
    return route.fulfill({
      status: out.status ?? 200,
      headers: { ...CORS, "Content-Type": out.type ?? "application/json" },
      body: out.body ?? JSON.stringify(out.json ?? {}),
    });
  });
  return calls;
}
