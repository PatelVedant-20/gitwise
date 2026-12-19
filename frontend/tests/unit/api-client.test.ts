import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiFetch, apiJson, configureApi } from "@/lib/api/client";
import { ApiError } from "@/lib/api/error";
import { errorBody, lastRequest, mockFetch, reply } from "../helpers/fetch";

beforeEach(() => {
  configureApi({ getToken: () => "token-1" });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("apiJson", () => {
  it("sends the bearer token and returns parsed JSON", async () => {
    const mock = mockFetch(reply({ body: { id: 1, login: "octocat" } }));
    const me = await apiJson<{ login: string }>("/api/v1/me");
    expect(me.login).toBe("octocat");
    const { url, headers } = lastRequest(mock);
    expect(url).toBe("http://localhost:8000/api/v1/me");
    expect(headers.get("Authorization")).toBe("Bearer token-1");
    expect(headers.get("Accept")).toBe("application/json");
  });

  it("waits for a token that has to be fetched first", async () => {
    configureApi({ getToken: async () => "late-token" });
    const mock = mockFetch(reply({ body: {} }));
    await apiJson("/api/v1/me");
    expect(lastRequest(mock).headers.get("Authorization")).toBe(
      "Bearer late-token",
    );
  });

  it("omits Authorization when signed out", async () => {
    configureApi({ getToken: () => null });
    const mock = mockFetch(reply({ body: {} }));
    await apiJson("/api/v1/health");
    expect(lastRequest(mock).headers.has("Authorization")).toBe(false);
  });

  it("builds the query string, repeating arrays and skipping undefined", async () => {
    const mock = mockFetch(reply({ body: {} }));
    await apiJson("/api/v1/repos/1/graph", {
      query: {
        depth: 2,
        expand: ["app", "(root)"],
        external: false,
        skipped: undefined,
        nothing: null,
      },
    });
    const url = new URL(lastRequest(mock).url);
    expect(url.searchParams.getAll("expand")).toEqual(["app", "(root)"]);
    expect(url.searchParams.get("depth")).toBe("2");
    expect(url.searchParams.get("external")).toBe("false");
    expect(url.searchParams.has("skipped")).toBe(false);
    expect(url.searchParams.has("nothing")).toBe(false);
  });

  it("encodes a path with special characters in the query", async () => {
    const mock = mockFetch(reply({ body: {} }));
    await apiJson("/api/v1/repos/1/files", { query: { path: "src/a b&c.py" } });
    expect(new URL(lastRequest(mock).url).searchParams.get("path")).toBe(
      "src/a b&c.py",
    );
  });

  it("sends a JSON body with a content type", async () => {
    const mock = mockFetch(reply({ status: 202, body: { job_id: 3 } }));
    await apiJson("/api/v1/repos", {
      method: "POST",
      json: { url: "https://github.com/o/n" },
    });
    const { init, headers } = lastRequest(mock);
    expect(init.method).toBe("POST");
    expect(init.body).toBe('{"url":"https://github.com/o/n"}');
    expect(headers.get("Content-Type")).toBe("application/json");
  });

  it("returns undefined for 204", async () => {
    mockFetch(reply({ status: 204 }));
    await expect(
      apiJson("/api/v1/repos/1", { method: "DELETE" }),
    ).resolves.toBeUndefined();
  });

  it("turns a bad body on a 200 into an ApiError", async () => {
    mockFetch(reply({ raw: "not json" }));
    await expect(apiJson("/api/v1/me")).rejects.toMatchObject({
      code: "unexpected_response",
    });
  });
});

describe("errors", () => {
  it("throws one ApiError type for any non-2xx status", async () => {
    mockFetch(
      reply({
        status: 422,
        body: errorBody(
          "validation_error",
          "Only github.com repositories are supported.",
        ),
      }),
    );
    const error = await apiJson("/api/v1/repos", {
      method: "POST",
      json: { url: "x" },
    }).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 422, code: "validation_error" });
  });

  it("reports a network failure as status 0 without leaking the cause", async () => {
    mockFetch(new TypeError("Failed to fetch"));
    const error = await apiJson("/api/v1/me").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 0, code: "network_error" });
    expect((error as ApiError).isNetwork).toBe(true);
    expect((error as ApiError).message).not.toContain("Failed to fetch");
  });

  it("lets an abort through unchanged so callers can ignore it", async () => {
    mockFetch(new DOMException("Aborted", "AbortError"));
    await expect(apiFetch("/api/v1/me")).rejects.toMatchObject({
      name: "AbortError",
    });
  });
});

describe("401 handling", () => {
  const unauthorized = () =>
    reply({ status: 401, body: errorBody("unauthorized", "Session expired.") });

  it("refreshes the token once and retries the request with it", async () => {
    const refreshToken = vi.fn().mockResolvedValue("token-2");
    const onSessionExpired = vi.fn();
    configureApi({ getToken: () => "token-1", refreshToken, onSessionExpired });
    const mock = mockFetch(unauthorized(), reply({ body: { ok: true } }));

    await expect(apiJson("/api/v1/me")).resolves.toEqual({ ok: true });
    expect(refreshToken).toHaveBeenCalledOnce();
    expect(mock).toHaveBeenCalledTimes(2);
    expect(lastRequest(mock, 0).headers.get("Authorization")).toBe(
      "Bearer token-1",
    );
    expect(lastRequest(mock, 1).headers.get("Authorization")).toBe(
      "Bearer token-2",
    );
    expect(onSessionExpired).not.toHaveBeenCalled();
  });

  it("reports the session as expired when the retry is unauthorized too", async () => {
    const refreshToken = vi.fn().mockResolvedValue("token-2");
    const onSessionExpired = vi.fn();
    configureApi({ getToken: () => "token-1", refreshToken, onSessionExpired });
    const mock = mockFetch(unauthorized(), unauthorized());

    await expect(apiJson("/api/v1/me")).rejects.toMatchObject({ status: 401 });
    expect(mock).toHaveBeenCalledTimes(2); // Never a third try
    expect(refreshToken).toHaveBeenCalledOnce();
    expect(onSessionExpired).toHaveBeenCalledOnce();
  });

  it("reports the session as expired when no new token can be had", async () => {
    const onSessionExpired = vi.fn();
    configureApi({
      getToken: () => "token-1",
      refreshToken: async () => null,
      onSessionExpired,
    });
    const mock = mockFetch(unauthorized());

    await expect(apiJson("/api/v1/me")).rejects.toMatchObject({
      code: "unauthorized",
    });
    expect(mock).toHaveBeenCalledTimes(1);
    expect(onSessionExpired).toHaveBeenCalledOnce();
  });

  it("shares one refresh between requests that fail together", async () => {
    let resolve: (token: string) => void = () => undefined;
    const refreshToken = vi.fn(
      () => new Promise<string>((done) => (resolve = done)),
    );
    configureApi({ getToken: () => "old", refreshToken });
    const mock = mockFetch(
      unauthorized(),
      unauthorized(),
      reply({ body: 1 }),
      reply({ body: 2 }),
    );

    const both = Promise.all([apiJson("/a"), apiJson("/b")]);
    await vi.waitFor(() => expect(refreshToken).toHaveBeenCalled());
    resolve("new");
    await expect(both).resolves.toEqual([1, 2]);
    expect(refreshToken).toHaveBeenCalledOnce();
    expect(mock).toHaveBeenCalledTimes(4);
  });

  it("does not refresh for other errors", async () => {
    const refreshToken = vi.fn();
    configureApi({ getToken: () => "t", refreshToken });
    mockFetch(
      reply({ status: 403, body: errorBody("repo_private", "Private.") }),
    );
    await expect(apiJson("/x")).rejects.toMatchObject({ status: 403 });
    expect(refreshToken).not.toHaveBeenCalled();
  });
});
