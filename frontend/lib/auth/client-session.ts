import { getSession, signOut } from "next-auth/react";
import { configureApi } from "@/lib/api/client";

/**
 * Browser side of the session. The API token lives only in this module's memory: it is
 * never written to localStorage, sessionStorage or a cookie. It lasts 15 minutes, and a new
 * one comes from the session endpoint, which re-reads the httpOnly session cookie.
 */
const EXPIRY_SKEW_MS = 30_000;

let cached: { token: string; expiresAt: number } | null = null;
let pending: Promise<string | null> | null = null;
let hadSession = false;
let signingOut = false;

async function fetchToken(): Promise<string | null> {
  try {
    const session = await getSession();
    if (session?.accessToken) {
      cached = {
        token: session.accessToken,
        expiresAt: session.accessTokenExpires,
      };
      hadSession = true;
      return cached.token;
    }
  } catch {
    // The session endpoint could not be reached. Treat it as having no token.
  }
  cached = null;
  return null;
}

/** Always asks the session endpoint. Requests made at the same time share one call. */
export function refreshAccessToken(): Promise<string | null> {
  pending ??= fetchToken().finally(() => {
    pending = null;
  });
  return pending;
}

/** The cached token while it is still good, otherwise a fresh one. */
export async function currentAccessToken(): Promise<string | null> {
  if (cached && cached.expiresAt - Date.now() > EXPIRY_SKEW_MS)
    return cached.token;
  return refreshAccessToken();
}

/** The API still refused a fresh token: end the session and say why. Runs once. */
export async function endExpiredSession(): Promise<void> {
  if (signingOut || !hadSession) return;
  signingOut = true;
  cached = null;
  await signOut({ redirectTo: "/signin?error=SessionExpired" });
}

/** Forgets the token held in memory, for an ordinary sign-out. */
export function forgetAccessToken(): void {
  cached = null;
  hadSession = false;
}

export function connectApiToSession(): void {
  configureApi({
    getToken: currentAccessToken,
    refreshToken: refreshAccessToken,
    onSessionExpired: () => void endExpiredSession(),
  });
}

/** Test hook: clears module state between tests. */
export function resetClientSession(): void {
  cached = null;
  pending = null;
  hadSession = false;
  signingOut = false;
}
