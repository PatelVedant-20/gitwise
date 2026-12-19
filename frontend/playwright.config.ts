import { defineConfig, devices } from "@playwright/test";
import { E2E_ENV, E2E_ORIGIN, E2E_PORT } from "./tests/e2e/env";

/**
 * Browser tests. The API is answered by the tests themselves, so no Docker, database or GitHub
 * account is needed. The app is built into its own folder and served on its own port, which
 * leaves a running dev server alone.
 *
 * Locally: `pnpm run e2e`. To use the Chrome that is already installed instead of downloading
 * a browser, set PW_CHANNEL=chrome. CI runs `pnpm exec playwright install chromium` first.
 */
const channel = process.env.PW_CHANNEL || undefined;

export default defineConfig({
  testDir: "tests/e2e",
  testMatch: "**/*.spec.ts",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI
    ? [["github"], ["html", { open: "never" }]]
    : [["list"]],
  use: {
    baseURL: E2E_ORIGIN,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    // Motion is off so screenshots and focus checks are steady.
    reducedMotion: "reduce",
  },
  projects: [
    {
      name: "desktop",
      use: {
        ...devices["Desktop Chrome"],
        channel,
        viewport: { width: 1280, height: 800 },
      },
    },
    {
      name: "phone",
      use: {
        ...devices["Desktop Chrome"],
        channel,
        viewport: { width: 320, height: 640 },
        isMobile: true,
        hasTouch: true,
      },
    },
  ],
  webServer: {
    command: `pnpm run build && pnpm exec next start -p ${E2E_PORT}`,
    url: `${E2E_ORIGIN}/signin`,
    env: E2E_ENV,
    reuseExistingServer: !process.env.CI,
    timeout: 300_000,
    stdout: "ignore",
    stderr: "pipe",
  },
});
