// Proves the frontend's session token is accepted by the real backend. Run: pnpm run check:auth
// Needs the API running (default http://localhost:8000) and AUTH_SECRET set the same on both
// sides. The secret is read from the environment, frontend/.env.local or the repo's .env,
// and is never printed.
import { existsSync, readFileSync } from "node:fs";
import { mintAccessToken } from "../lib/auth/session-token.ts";

function fromEnvFile(path, name) {
  if (!existsSync(path)) return undefined;
  const line = readFileSync(path, "utf8")
    .split(/\r?\n/)
    .find((entry) => entry.startsWith(`${name}=`));
  return (
    line
      ?.slice(name.length + 1)
      .trim()
      .replace(/^["']|["']$/g, "") || undefined
  );
}

const read = (name) =>
  process.env[name] ||
  fromEnvFile(new URL("../.env.local", import.meta.url), name) ||
  fromEnvFile(new URL("../../.env", import.meta.url), name);

const secret = read("AUTH_SECRET");
const api = (read("NEXT_PUBLIC_API_URL") || "http://localhost:8000").replace(
  /\/+$/,
  "",
);
if (!secret) {
  console.error(
    "AUTH_SECRET is not set in the environment, frontend/.env.local or ../.env.",
  );
  process.exit(1);
}

const identity = {
  sub: "424242",
  login: "gitwise-token-check",
  avatar_url: "https://example.com/a.png",
};

async function status(label, token) {
  const response = await fetch(`${api}/api/v1/me`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  }).catch(() => null);
  if (!response) {
    console.error(
      `FAIL  ${label}: could not reach ${api}. Is the API running?`,
    );
    process.exit(1);
  }
  return {
    code: response.status,
    body: response.ok ? await response.json() : null,
  };
}

const good = await mintAccessToken(identity, secret);
const wrongSecret = await mintAccessToken(
  identity,
  `${secret}-wrong`.padEnd(32, "x"),
);
const expired = await mintAccessToken(identity, secret, -60);

const checks = [
  [
    "valid token is accepted",
    await status("valid", good.token),
    (r) =>
      r.code === 200 &&
      r.body.login === identity.login &&
      r.body.github_id === 424242,
  ],
  [
    "token signed with another secret is refused",
    await status("wrong secret", wrongSecret.token),
    (r) => r.code === 401,
  ],
  [
    "expired token is refused",
    await status("expired", expired.token),
    (r) => r.code === 401,
  ],
  [
    "missing token is refused",
    await status("none", null),
    (r) => r.code === 401,
  ],
];

let failed = false;
for (const [label, result, ok] of checks) {
  const pass = ok(result);
  failed ||= !pass;
  console.log(`${pass ? "PASS" : "FAIL"}  ${label} (HTTP ${result.code})`);
}
process.exitCode = failed ? 1 : 0;
