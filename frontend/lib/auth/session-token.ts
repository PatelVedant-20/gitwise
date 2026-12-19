import { jwtVerify, SignJWT, type JWTPayload } from "jose";

/**
 * The session token is a plain HS256 JWT signed with AUTH_SECRET, so the API can verify it
 * with the same secret (ADR-0007). Auth.js would otherwise encrypt it.
 */
const ALGORITHM = "HS256";
const MIN_SECRET_LENGTH = 32;

/** How long the Auth.js session cookie lasts, and how often it is renewed. */
export const SESSION_MAX_AGE_SECONDS = 24 * 60 * 60;
export const SESSION_UPDATE_AGE_SECONDS = 60 * 60;
/** The token the browser sends to the API. Short, because it cannot be revoked. */
export const ACCESS_TOKEN_SECONDS = 15 * 60;

type Secret = string | readonly string[];

function key(secret: string): Uint8Array {
  if (secret.length < MIN_SECRET_LENGTH) {
    throw new Error(
      `AUTH_SECRET must be at least ${MIN_SECRET_LENGTH} characters.`,
    );
  }
  return new TextEncoder().encode(secret);
}

function secrets(secret: Secret): string[] {
  return typeof secret === "string" ? [secret] : [...secret];
}

export type EncodeParams = {
  token?: JWTPayload;
  secret: Secret;
  /** Names the cookie the token is for. It is stored in the token and checked on decode. */
  salt: string;
  maxAge?: number;
};

/** Auth.js `jwt.encode`: signs the payload as an HS256 JWT. Newest secret first. */
export async function encodeSessionToken({
  token = {},
  secret,
  salt,
  maxAge = SESSION_MAX_AGE_SECONDS,
}: EncodeParams): Promise<string> {
  const now = Math.floor(Date.now() / 1000);
  return new SignJWT({ ...token, salt })
    .setProtectedHeader({ alg: ALGORITHM })
    .setIssuedAt(now)
    .setExpirationTime(now + maxAge)
    .sign(key(secrets(secret)[0]));
}

export type DecodeParams = {
  token?: string;
  secret: Secret;
  salt: string;
};

/**
 * Auth.js `jwt.decode`: verifies the signature, the algorithm, the expiry and that the token
 * was made for this cookie. Returns null for anything else, never throws on a bad token.
 */
export async function decodeSessionToken({
  token,
  secret,
  salt,
}: DecodeParams): Promise<JWTPayload | null> {
  if (!token) return null;
  for (const candidate of secrets(secret)) {
    try {
      const { payload } = await jwtVerify(token, key(candidate), {
        algorithms: [ALGORITHM],
        requiredClaims: ["exp"],
      });
      return payload.salt === salt ? payload : null;
    } catch {
      // Wrong key, bad signature, expired or malformed: try the next secret, then give up.
    }
  }
  return null;
}

export type AccessTokenIdentity = {
  sub: string;
  login: string;
  avatar_url?: string | null;
};

export type AccessToken = { token: string; expiresAt: number };

/**
 * A fresh token for the API, with exactly the claims the backend reads: `sub`, `login`,
 * optional `avatar_url`, and `exp`. `expiresAt` is in milliseconds.
 */
export async function mintAccessToken(
  { sub, login, avatar_url }: AccessTokenIdentity,
  secret: string,
  lifetimeSeconds = ACCESS_TOKEN_SECONDS,
): Promise<AccessToken> {
  const now = Math.floor(Date.now() / 1000);
  const exp = now + lifetimeSeconds;
  const claims: JWTPayload = { login, ...(avatar_url ? { avatar_url } : {}) };
  const token = await new SignJWT(claims)
    .setProtectedHeader({ alg: ALGORITHM })
    .setSubject(sub)
    .setIssuedAt(now)
    .setExpirationTime(exp)
    .sign(key(secret));
  return { token, expiresAt: exp * 1000 };
}
