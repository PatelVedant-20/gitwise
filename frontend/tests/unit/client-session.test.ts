import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const getSession = vi.fn();
const signOut = vi.fn();
vi.mock("next-auth/react", () => ({
  getSession: () => getSession(),
  signOut: (o: unknown) => signOut(o),
}));

import {
  currentAccessToken,
  endExpiredSession,
  forgetAccessToken,
  refreshAccessToken,
  resetClientSession,
} from "@/lib/auth/client-session";

const session = (token: string, inMs: number) => ({
  accessToken: token,
  accessTokenExpires: Date.now() + inMs,
});

beforeEach(() => {
  resetClientSession();
  getSession.mockReset();
  signOut.mockReset();
});
afterEach(() => {
  localStorage.clear();
  sessionStorage.clear();
});

describe("access token in memory", () => {
  it("fetches once and reuses the token until it is about to expire", async () => {
    getSession.mockResolvedValue(session("t1", 10 * 60_000));
    expect(await currentAccessToken()).toBe("t1");
    expect(await currentAccessToken()).toBe("t1");
    expect(getSession).toHaveBeenCalledOnce();
  });

  it("gets a new token when the cached one is within 30 seconds of expiry", async () => {
    getSession
      .mockResolvedValueOnce(session("old", 10_000))
      .mockResolvedValueOnce(session("new", 600_000));
    expect(await currentAccessToken()).toBe("old");
    expect(await currentAccessToken()).toBe("new");
    expect(getSession).toHaveBeenCalledTimes(2);
  });

  it("returns null when signed out, or when the session endpoint is unreachable", async () => {
    getSession.mockResolvedValueOnce(null);
    expect(await currentAccessToken()).toBeNull();
    getSession.mockRejectedValueOnce(new Error("offline"));
    expect(await refreshAccessToken()).toBeNull();
  });

  it("shares one session request between callers that ask together", async () => {
    getSession.mockResolvedValue(session("t", 600_000));
    await Promise.all([
      refreshAccessToken(),
      refreshAccessToken(),
      currentAccessToken(),
    ]);
    expect(getSession).toHaveBeenCalledOnce();
  });

  it("never writes the token to browser storage", async () => {
    getSession.mockResolvedValue(session("secret-token", 600_000));
    await currentAccessToken();
    expect(JSON.stringify({ ...localStorage })).not.toContain("secret-token");
    expect(JSON.stringify({ ...sessionStorage })).not.toContain("secret-token");
    expect(document.cookie).not.toContain("secret-token");
  });
});

describe("ending an expired session", () => {
  it("signs out once, with a message, after a session existed", async () => {
    getSession.mockResolvedValue(session("t", 600_000));
    await currentAccessToken();
    await endExpiredSession();
    await endExpiredSession();
    expect(signOut).toHaveBeenCalledOnce();
    expect(signOut).toHaveBeenCalledWith({
      redirectTo: "/signin?error=SessionExpired",
    });
  });

  it("does nothing for a visitor who was never signed in", async () => {
    getSession.mockResolvedValue(null);
    await currentAccessToken();
    await endExpiredSession();
    expect(signOut).not.toHaveBeenCalled();
  });

  it("forgets the token on an ordinary sign-out", async () => {
    getSession
      .mockResolvedValueOnce(session("t1", 600_000))
      .mockResolvedValueOnce(session("t2", 600_000));
    await currentAccessToken();
    forgetAccessToken();
    expect(await currentAccessToken()).toBe("t2");
  });
});
