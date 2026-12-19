import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { configureApi } from "@/lib/api/client";
import { api, queryKeys } from "@/lib/api/endpoints";
import { lastRequest, mockFetch, reply } from "../helpers/fetch";

beforeEach(() => configureApi({ getToken: () => "t" }));
afterEach(() => vi.unstubAllGlobals());

async function call(
  run: () => Promise<unknown>,
  response = reply({ body: {} }),
) {
  const mock = mockFetch(response);
  await run();
  const { url, init } = lastRequest(mock);
  const parsed = new URL(url);
  return {
    path: parsed.pathname,
    search: parsed.searchParams,
    method: init.method ?? "GET",
    body: init.body,
  };
}

describe("api endpoints", () => {
  it("lists repos with paging", async () => {
    const sent = await call(() => api.listRepos({ limit: 20, offset: 40 }));
    expect(sent.path).toBe("/api/v1/repos");
    expect(sent.search.get("limit")).toBe("20");
    expect(sent.search.get("offset")).toBe("40");
  });

  it("adds a repo with the URL as the body", async () => {
    const sent = await call(() =>
      api.addRepo("https://github.com/pallets/flask"),
    );
    expect(sent).toMatchObject({
      path: "/api/v1/repos",
      method: "POST",
      body: '{"url":"https://github.com/pallets/flask"}',
    });
  });

  it("removes a repo with DELETE and accepts 204", async () => {
    const sent = await call(() => api.removeRepo(7), reply({ status: 204 }));
    expect(sent).toMatchObject({ path: "/api/v1/repos/7", method: "DELETE" });
  });

  it("asks for a file by path and explains one with POST", async () => {
    const file = await call(() => api.getFile(3, "app/service.py"));
    expect(file.path).toBe("/api/v1/repos/3/files");
    expect(file.search.get("path")).toBe("app/service.py");

    const explain = await call(() => api.explainFile(3, "app/service.py"));
    expect(explain).toMatchObject({
      path: "/api/v1/repos/3/explain",
      method: "POST",
      body: '{"path":"app/service.py"}',
    });
  });

  it("passes graph options as query parameters", async () => {
    const sent = await call(() =>
      api.getGraph(3, { depth: 1, expand: ["app"], external: true }),
    );
    expect(sent.path).toBe("/api/v1/repos/3/graph");
    expect(sent.search.getAll("expand")).toEqual(["app"]);
    expect(sent.search.get("external")).toBe("true");
  });

  it("reads chat sessions and a conversation", async () => {
    expect((await call(() => api.listChatSessions(3))).path).toBe(
      "/api/v1/repos/3/chat/sessions",
    );
    expect((await call(() => api.getChatHistory(3, 9))).path).toBe(
      "/api/v1/repos/3/chat/sessions/9/messages",
    );
  });

  it("starts an analysis run with POST", async () => {
    expect(await call(() => api.runAnalysis(3))).toMatchObject({
      path: "/api/v1/repos/3/analysis",
      method: "POST",
    });
  });
});

describe("queryKeys", () => {
  it("nest under the repo so invalidating a repo covers everything about it", () => {
    expect(queryKeys.summary(3).slice(0, 2)).toEqual(queryKeys.repo(3));
    expect(queryKeys.chatHistory(3, 9).slice(0, 3)).toEqual(
      queryKeys.chatSessions(3),
    );
  });
});
