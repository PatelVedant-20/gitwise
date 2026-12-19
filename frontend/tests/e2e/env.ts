/** Settings shared by the Playwright config and the tests. Nothing here is a real secret. */
export const E2E_PORT = 3100;
export const E2E_ORIGIN = `http://localhost:${E2E_PORT}`;
/** The API's address. Nothing listens here: the tests answer every request to it themselves. */
export const E2E_API = "http://api.test";
export const E2E_SECRET =
  "playwright-only-secret-playwright-only-secret-0123456789";

export const E2E_ENV: Record<string, string> = {
  NEXT_DIST_DIR: ".next-e2e",
  NEXT_PUBLIC_API_URL: E2E_API,
  AUTH_URL: E2E_ORIGIN,
  AUTH_TRUST_HOST: "true",
  AUTH_SECRET: E2E_SECRET,
  AUTH_GITHUB_ID: "e2e-client-id",
  AUTH_GITHUB_SECRET: "e2e-client-secret",
};
