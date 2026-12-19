// @vitest-environment node
import { decodeJwt } from "jose";
import type { Account, Profile, Session } from "next-auth";
import type { JWT } from "next-auth/jwt";
import { afterEach, describe, expect, it, vi } from "vitest";
import { authConfig } from "@/lib/auth/config";
import {
  decodeSessionToken,
  encodeSessionToken,
} from "@/lib/auth/session-token";

const SECRET = "a-test-secret-that-is-at-least-32-characters-long";

afterEach(() => vi.unstubAllEnvs());

const jwtCallback = authConfig.callbacks!.jwt!;
const sessionCallback = authConfig.callbacks!.session!;

const profile = {
  id: 583231,
  login: "octocat",
  avatar_url: "https://avatars.example/u/583231",
  email: "private@example.com",
} as unknown as Profile;

describe("auth config", () => {
  it("asks GitHub for no scopes, so only public information", () => {
    const github = authConfig.providers![0] as {
      options?: { authorization?: { params?: { scope?: string } } };
    };
    expect(github.options?.authorization?.params?.scope).toBe("");
  });

  it("uses the HS256 encode and decode, with a JWT session", () => {
    expect(authConfig.session?.strategy).toBe("jwt");
    expect(authConfig.jwt?.encode).toBe(encodeSessionToken);
    expect(authConfig.jwt?.decode).toBe(decodeSessionToken);
  });

  it("keeps only the identity from the GitHub profile, never the GitHub token or email", async () => {
    const account = {
      access_token: "gho_secret",
      provider: "github",
    } as unknown as Account;
    const token = await jwtCallback({
      token: { name: "x" },
      profile,
      account,
    } as Parameters<typeof jwtCallback>[0]);
    expect(token).toMatchObject({
      sub: "583231",
      login: "octocat",
      avatar_url: profile.avatar_url,
    });
    expect(JSON.stringify(token)).not.toContain("gho_secret");
    expect(JSON.stringify(token)).not.toContain("private@example.com");
  });

  it("leaves the token alone on later requests, when there is no profile", async () => {
    const existing: JWT = { sub: "1", login: "a", avatar_url: null };
    const token = await jwtCallback({ token: existing } as Parameters<
      typeof jwtCallback
    >[0]);
    expect(token).toEqual(existing);
  });

  it("puts a fresh API token and its expiry in the session", async () => {
    vi.stubEnv("AUTH_SECRET", SECRET);
    const result = (await sessionCallback({
      session: {
        user: { name: "ignored" },
        expires: "2027-01-01T00:00:00.000Z",
      } as Session,
      token: {
        sub: "583231",
        login: "octocat",
        avatar_url: "https://avatars.example/u/583231",
      },
    } as unknown as Parameters<typeof sessionCallback>[0])) as Session;

    const claims = decodeJwt(result.accessToken);
    expect(claims).toMatchObject({ sub: "583231", login: "octocat" });
    expect(result.accessTokenExpires).toBe((claims.exp ?? 0) * 1000);
    expect(result.user).toMatchObject({ login: "octocat", name: "octocat" });
  });

  it("fails loudly when AUTH_SECRET is missing", async () => {
    vi.stubEnv("AUTH_SECRET", "");
    await expect(
      sessionCallback({
        session: { user: {} } as Session,
        token: { sub: "1", login: "a" },
      } as unknown as Parameters<typeof sessionCallback>[0]),
    ).rejects.toThrow(/AUTH_SECRET/);
  });
});
