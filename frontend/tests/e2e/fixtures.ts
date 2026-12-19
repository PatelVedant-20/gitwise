import AxeBuilder from "@axe-core/playwright";
import { expect, test as base, type Page } from "@playwright/test";
import { SignJWT } from "jose";
import { E2E_ORIGIN, E2E_SECRET } from "./env";
import { mockApi, type Call, type Overrides } from "./mock-api";

type Fixtures = {
  /** Signs in as a test user and answers the API. Returns the requests made. */
  signedIn: (overrides?: Overrides) => Promise<Call[]>;
};

async function sessionCookie(): Promise<string> {
  const now = Math.floor(Date.now() / 1000);
  return new SignJWT({
    sub: "424242",
    login: "vedant",
    salt: "authjs.session-token",
  })
    .setProtectedHeader({ alg: "HS256" })
    .setIssuedAt(now)
    .setExpirationTime(now + 3600)
    .sign(new TextEncoder().encode(E2E_SECRET));
}

export const test = base.extend<Fixtures>({
  signedIn: async ({ page, context }, provide) => {
    await provide(async (overrides) => {
      await context.addCookies([
        {
          name: "authjs.session-token",
          value: await sessionCookie(),
          url: E2E_ORIGIN,
          httpOnly: true,
        },
      ]);
      return mockApi(page, overrides);
    });
  },
});
export { expect };

const WCAG = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

/** Fails with a readable list when axe finds a WCAG 2.2 AA problem, including colour contrast. */
export async function expectNoViolations(page: Page, label: string) {
  const { violations } = await new AxeBuilder({ page })
    .withTags(WCAG)
    .analyze();
  const summary = violations.map(
    (v) =>
      `${v.id} (${v.impact}): ${v.nodes
        .slice(0, 3)
        .map((n) => n.target.join(" "))
        .join(" | ")}`,
  );
  expect(summary, `${label}: accessibility violations`).toEqual([]);
}

/** True when the page scrolls sideways, which it should never do. */
export async function scrollsSideways(page: Page): Promise<boolean> {
  return page.evaluate(
    () =>
      document.documentElement.scrollWidth >
      document.documentElement.clientWidth,
  );
}
