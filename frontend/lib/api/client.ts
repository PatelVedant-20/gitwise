import { apiBaseUrl } from "@/lib/env";
import { errorFromResponse, networkError, unexpectedResponse } from "./error";

export type ApiConfig = {
  /** The current access token, or null when signed out. May wait for a fresh one. */
  getToken: () => string | null | Promise<string | null>;
  /** Asks the session for a fresh token. Called at most once per failed request. */
  refreshToken?: () => Promise<string | null>;
  /** Called when a request is still unauthorized after a refresh. */
  onSessionExpired?: () => void;
};

let config: ApiConfig = { getToken: () => null };
let refreshing: Promise<string | null> | null = null;

export function configureApi(next: ApiConfig): void {
  config = next;
}

type QueryValue =
  string | number | boolean | null | undefined | readonly string[];

export type RequestOptions = Omit<RequestInit, "body"> & {
  query?: Record<string, QueryValue>;
  /** Sent as JSON. */
  json?: unknown;
};

function buildUrl(path: string, query?: Record<string, QueryValue>): string {
  const url = new URL(`${apiBaseUrl()}${path}`);
  for (const [key, value] of Object.entries(query ?? {})) {
    if (value === undefined || value === null) continue;
    if (Array.isArray(value)) {
      for (const item of value) url.searchParams.append(key, item);
    } else {
      url.searchParams.set(key, String(value));
    }
  }
  return url.toString();
}

function refreshOnce(): Promise<string | null> {
  const refresh = config.refreshToken;
  if (!refresh) return Promise.resolve(null);
  refreshing ??= refresh().finally(() => {
    refreshing = null;
  });
  return refreshing;
}

async function send(
  path: string,
  options: RequestOptions,
  token: string | null,
): Promise<Response> {
  const { query, json, headers, ...init } = options;
  const merged = new Headers(headers);
  if (token) merged.set("Authorization", `Bearer ${token}`);
  if (json !== undefined) merged.set("Content-Type", "application/json");
  try {
    return await fetch(buildUrl(path, query), {
      ...init,
      headers: merged,
      body: json === undefined ? undefined : JSON.stringify(json),
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError")
      throw error;
    throw networkError();
  }
}

/**
 * Calls the API and returns the raw response for streaming. Throws `ApiError` for any
 * non-2xx status. On a 401 it asks the session for a new token and retries once; if that
 * fails too it reports the session as expired.
 */
export async function apiFetch(
  path: string,
  options: RequestOptions = {},
): Promise<Response> {
  let response = await send(path, options, await config.getToken());

  if (response.status === 401) {
    const fresh = await refreshOnce();
    if (fresh) response = await send(path, options, fresh);
    if (response.status === 401) {
      config.onSessionExpired?.();
    }
  }

  if (!response.ok) throw await errorFromResponse(response);
  return response;
}

/** Calls the API and returns the parsed JSON body (undefined for 204). */
export async function apiJson<T>(
  path: string,
  options: RequestOptions = {},
): Promise<T> {
  const headers = new Headers(options.headers);
  headers.set("Accept", "application/json");
  const response = await apiFetch(path, { ...options, headers });
  if (response.status === 204) return undefined as T;
  try {
    return (await response.json()) as T;
  } catch {
    throw unexpectedResponse(response.status);
  }
}
