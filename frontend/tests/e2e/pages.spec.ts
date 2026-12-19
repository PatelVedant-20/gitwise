import type { Page } from "@playwright/test";
import { expect, expectNoViolations, scrollsSideways, test } from "./fixtures";

type Case = { name: string; url: string; ready: (page: Page) => Promise<void> };

const signedInPages: Case[] = [
  {
    name: "dashboard",
    url: "/repos",
    ready: (p) =>
      expect(p.getByRole("link", { name: "example/sample" })).toBeVisible(),
  },
  {
    name: "overview",
    url: "/repos/3",
    ready: (p) =>
      expect(p.getByRole("heading", { level: 1 })).toContainText("example"),
  },
  {
    name: "chat, new",
    url: "/repos/3/chat",
    ready: (p) =>
      expect(p.getByRole("link", { name: "Order totals" })).toBeVisible(),
  },
  {
    name: "chat, saved conversation",
    url: "/repos/3/chat?s=8",
    ready: (p) =>
      expect(
        p.getByRole("button", { name: "app/service.py:L8-L13, lines 8 to 13" }),
      ).toBeVisible(),
  },
  {
    name: "files, empty",
    url: "/repos/3/files",
    ready: (p) => expect(p.getByRole("tree")).toBeVisible(),
  },
  {
    name: "files, a file with lines selected",
    url: "/repos/3/files?path=app%2Fservice.py#L8-L13",
    ready: (p) =>
      expect(p.getByRole("region", { name: "app/service.py" })).toContainText(
        "def order_total",
      ),
  },
  {
    name: "graph, dependencies",
    url: "/repos/3/graph",
    ready: (p) =>
      expect(p.getByRole("button", { name: /^app\// })).toBeVisible(),
  },
  {
    name: "graph, architecture",
    url: "/repos/3/graph?view=architecture",
    ready: (p) =>
      expect(p.getByRole("table", { name: "Module groups" })).toBeVisible(),
  },
  {
    name: "analysis",
    url: "/repos/3/analysis",
    ready: (p) =>
      expect(
        p.getByRole("table", { name: "Tech debt hotspots" }),
      ).toBeVisible(),
  },
];

for (const { name, url, ready } of signedInPages) {
  test.describe(name, () => {
    test("has no WCAG 2.2 AA violations, including colour contrast", async ({
      page,
      signedIn,
    }) => {
      await signedIn();
      await page.goto(url);
      await ready(page);
      await expectNoViolations(page, name);
    });

    test("does not scroll sideways, and has one main landmark and one h1", async ({
      page,
      signedIn,
    }) => {
      await signedIn();
      await page.goto(url);
      await ready(page);
      expect(await scrollsSideways(page)).toBe(false);
      await expect(page.getByRole("main")).toHaveCount(1);
      await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
    });
  });
}

test.describe("signed out", () => {
  for (const [name, url] of [
    ["landing page", "/"],
    ["sign-in page", "/signin"],
  ] as const) {
    test(`${name} has no violations and does not scroll sideways`, async ({
      page,
    }) => {
      await page.goto(url);
      await expect(page.getByRole("main")).toBeVisible();
      await expectNoViolations(page, name);
      expect(await scrollsSideways(page)).toBe(false);
    });
  }

  test("a repository page sends you to sign in", async ({ page }) => {
    await page.goto("/repos/3/chat");
    await expect(page).toHaveURL(/\/signin/);
    await expect(page.getByRole("button", { name: /GitHub/ })).toBeVisible();
  });
});

test("every page has its own title", async ({ page, signedIn }) => {
  await signedIn();
  const titles = new Set<string>();
  for (const { url, ready } of signedInPages) {
    await page.goto(url);
    await ready(page);
    titles.add(await page.title());
  }
  expect(titles.size).toBe(6);
});
