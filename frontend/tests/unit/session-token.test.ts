// @vitest-environment node
import { decodeJwt, decodeProtectedHeader, SignJWT } from "jose";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ACCESS_TOKEN_SECONDS,
  decodeSessionToken,
  encodeSessionToken,
  mintAccessToken,
} from "@/lib/auth/session-token";

const SECRET = "a-test-secret-that-is-at-least-32-characters-long";
const OTHER_SECRET = "a-different-secret-that-is-also-32-characters-";
const SALT = "authjs.session-token";

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-12-19T12:00:00Z"));
});
afterEach(() => vi.useRealTimers());

describe("session cookie token", () => {
  it("is a plain HS256 JWT, not an encrypted one", async () => {
    const token = await encodeSessionToken({
      token: { sub: "12345", login: "octocat" },
      secret: SECRET,
      salt: SALT,
    });
    expect(token.split(".")).toHaveLength(3);
    expect(decodeProtectedHeader(token)).toEqual({ alg: "HS256" });
    expect(decodeJwt(token)).toMatchObject({ sub: "12345", login: "octocat" });
  });

  it("round-trips the payload", async () => {
    const token = await encodeSessionToken({
      token: { sub: "1", login: "a" },
      secret: SECRET,
      salt: SALT,
    });
    await expect(
      decodeSessionToken({ token, secret: SECRET, salt: SALT }),
    ).resolves.toMatchObject({
      sub: "1",
      login: "a",
    });
  });

  it("sets a fresh expiry even if the payload carries an old one", async () => {
    const token = await encodeSessionToken({
      token: { sub: "1", exp: 1, iat: 1 },
      secret: SECRET,
      salt: SALT,
      maxAge: 3600,
    });
    const now = Math.floor(Date.now() / 1000);
    expect(decodeJwt(token).exp).toBe(now + 3600);
    expect(decodeJwt(token).iat).toBe(now);
  });

  it("rejects a wrong secret, a tampered body and garbage", async () => {
    const token = await encodeSessionToken({
      token: { sub: "1" },
      secret: SECRET,
      salt: SALT,
    });
    const [head, body, signature] = token.split(".");
    const forgedBody = Buffer.from(
      JSON.stringify({ sub: "999", exp: 9999999999, salt: SALT }),
    ).toString("base64url");
    for (const bad of [
      token,
      `${head}.${forgedBody}.${signature}`,
      "not-a-jwt",
      "",
    ]) {
      const secret = bad === token ? OTHER_SECRET : SECRET;
      await expect(
        decodeSessionToken({ token: bad, secret, salt: SALT }),
      ).resolves.toBeNull();
    }
    expect(body).toBeTruthy();
  });

  it("rejects an expired token", async () => {
    const token = await encodeSessionToken({
      token: { sub: "1" },
      secret: SECRET,
      salt: SALT,
      maxAge: 60,
    });
    vi.setSystemTime(new Date("2026-12-19T12:02:00Z"));
    await expect(
      decodeSessionToken({ token, secret: SECRET, salt: SALT }),
    ).resolves.toBeNull();
  });

  it("rejects a token made for another cookie", async () => {
    const token = await encodeSessionToken({
      token: { sub: "1" },
      secret: SECRET,
      salt: "other-cookie",
    });
    await expect(
      decodeSessionToken({ token, secret: SECRET, salt: SALT }),
    ).resolves.toBeNull();
  });

  it("rejects algorithm confusion: an unsigned token and one signed with HS512", async () => {
    const key = new TextEncoder().encode(SECRET);
    const claims = { sub: "1", salt: SALT };
    const hs512 = await new SignJWT(claims)
      .setProtectedHeader({ alg: "HS512" })
      .setExpirationTime("1h")
      .sign(key);
    const none = [
      Buffer.from('{"alg":"none"}').toString("base64url"),
      Buffer.from(JSON.stringify({ ...claims, exp: 9999999999 })).toString(
        "base64url",
      ),
      "",
    ].join(".");
    for (const token of [hs512, none]) {
      await expect(
        decodeSessionToken({ token, secret: SECRET, salt: SALT }),
      ).resolves.toBeNull();
    }
  });

  it("rejects a token without an expiry", async () => {
    const token = await new SignJWT({ sub: "1", salt: SALT })
      .setProtectedHeader({ alg: "HS256" })
      .sign(new TextEncoder().encode(SECRET));
    await expect(
      decodeSessionToken({ token, secret: SECRET, salt: SALT }),
    ).resolves.toBeNull();
  });

  it("signs with the newest secret and still accepts the previous one", async () => {
    const old = await encodeSessionToken({
      token: { sub: "1" },
      secret: OTHER_SECRET,
      salt: SALT,
    });
    const rotated = [SECRET, OTHER_SECRET];
    await expect(
      decodeSessionToken({ token: old, secret: rotated, salt: SALT }),
    ).resolves.toMatchObject({ sub: "1" });
    const fresh = await encodeSessionToken({
      token: { sub: "1" },
      secret: rotated,
      salt: SALT,
    });
    await expect(
      decodeSessionToken({ token: fresh, secret: SECRET, salt: SALT }),
    ).resolves.not.toBeNull();
  });

  it("refuses a short secret", async () => {
    await expect(
      encodeSessionToken({ token: {}, secret: "short", salt: SALT }),
    ).rejects.toThrow(/at least 32/);
  });
});

describe("access token for the API", () => {
  it("carries exactly the claims the backend reads", async () => {
    const { token, expiresAt } = await mintAccessToken(
      {
        sub: "12345",
        login: "octocat",
        avatar_url: "https://avatars.example/u/1",
      },
      SECRET,
    );
    const now = Math.floor(Date.now() / 1000);
    expect(decodeProtectedHeader(token)).toEqual({ alg: "HS256" });
    expect(decodeJwt(token)).toEqual({
      sub: "12345",
      login: "octocat",
      avatar_url: "https://avatars.example/u/1",
      iat: now,
      exp: now + ACCESS_TOKEN_SECONDS,
    });
    expect(expiresAt).toBe((now + ACCESS_TOKEN_SECONDS) * 1000);
  });

  it("omits avatar_url when there is none, and never carries a salt", async () => {
    const { token } = await mintAccessToken(
      { sub: "1", login: "a", avatar_url: null },
      SECRET,
    );
    const claims = decodeJwt(token);
    expect("avatar_url" in claims).toBe(false);
    expect("salt" in claims).toBe(false);
  });

  it("is short-lived", () => {
    expect(ACCESS_TOKEN_SECONDS).toBeLessThanOrEqual(15 * 60);
  });

  it("is not accepted as a session cookie", async () => {
    const { token } = await mintAccessToken({ sub: "1", login: "a" }, SECRET);
    await expect(
      decodeSessionToken({ token, secret: SECRET, salt: SALT }),
    ).resolves.toBeNull();
  });
});
