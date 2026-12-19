import { analysis, repo } from "./data";
import { expect, expectNoViolations, scrollsSideways, test } from "./fixtures";

test.describe("dashboard", () => {
  test("adds a repository from its address and opens it", async ({
    page,
    signedIn,
  }) => {
    const calls = await signedIn();
    await page.goto("/repos");
    await page
      .getByLabel("GitHub repository URL")
      .fill("https://github.com/pallets/flask");
    await page.getByRole("button", { name: "Add repository" }).click();
    await expect(page).toHaveURL(/\/repos\/7$/);
    expect(
      calls.find((c) => c.method === "POST" && c.path === "/api/v1/repos")
        ?.body,
    ).toEqual({
      url: "https://github.com/pallets/flask",
    });
  });

  test("refuses an address that is not a GitHub repository, without calling the API", async ({
    page,
    signedIn,
  }) => {
    const calls = await signedIn();
    await page.goto("/repos");
    await page
      .getByLabel("GitHub repository URL")
      .fill("https://example.com/not/github");
    await page.getByRole("button", { name: "Add repository" }).click();
    await expect(page.getByRole("alert").first()).toBeVisible();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });
});

test.describe("keyboard", () => {
  test("the first Tab reaches the skip link, and it moves focus past the navigation", async ({
    page,
    signedIn,
  }) => {
    await signedIn();
    await page.goto("/repos/3");
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await page.keyboard.press("Tab");
    const skip = page.getByRole("link", { name: "Skip to main content" });
    await expect(skip).toBeFocused();
    await expect(skip).toBeVisible();
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/#main$/);
  });
});

test.describe("chat", () => {
  test("asks a question, replaces the streamed text with the saved answer, and shows the cited code", async ({
    page,
    signedIn,
  }) => {
    const calls = await signedIn();
    await page.goto("/repos/3/chat");
    const box = page.getByRole("textbox", { name: "Ask about this repo" });
    await box.fill("How is an order total calculated?");
    await box.press("Enter");

    // The streamed draft cited lines 8 to 99. The saved answer says 8 to 13, and wins.
    await expect(
      page.getByRole("button", {
        name: "app/service.py:L8-L13, lines 8 to 13",
      }),
    ).toBeVisible();
    await expect(page.getByText("L99")).toHaveCount(0);
    await expect(
      page.getByText("1 citation verified against retrieved code"),
    ).toBeVisible();
    await expect(
      page.getByRole("region", { name: "app/service.py, lines 8 to 13" }),
    ).toContainText("def order_total");
    await expect(
      page.getByText("Answer complete. 1 citation verified."),
    ).toBeAttached();
    await expect(page).toHaveURL(/\/chat\?s=11$/);

    // The saved conversation is reloaded after the answer. Wait for that request, then check the
    // turn is shown once: the streamed copy must not stay beside the saved one.
    await expect
      .poll(() =>
        calls.some(
          (c) =>
            c.method === "GET" &&
            c.path === "/api/v1/repos/3/chat/sessions/11/messages",
        ),
      )
      .toBe(true);
    await expect(page.getByRole("article")).toHaveCount(1);
    await expect(
      page.getByRole("button", {
        name: "app/service.py:L8-L13, lines 8 to 13",
      }),
    ).toHaveCount(1);

    const post = calls.find(
      (c) => c.method === "POST" && c.path === "/api/v1/repos/3/chat",
    );
    expect(post?.body).toEqual({
      message: "How is an order total calculated?",
    });
    expect(
      calls.filter((c) => c.method === "POST" && c.path.endsWith("/chat")),
    ).toHaveLength(1);
  });

  test("a suggestion from the overview fills the box and sends nothing", async ({
    page,
    signedIn,
  }) => {
    const calls = await signedIn();
    await page.goto("/repos/3");
    await page
      .getByRole("link", { name: "What does this repository do?" })
      .click();
    await expect(
      page.getByRole("textbox", { name: "Ask about this repo" }),
    ).toHaveValue("What does this repository do?");
    await expect(page).toHaveURL(/\/repos\/3\/chat$/);
    expect(
      calls.some((c) => c.method === "POST" && c.path.endsWith("/chat")),
    ).toBe(false);
  });

  test("shows a plain message when the answer fails, and does not retry on its own", async ({
    page,
    signedIn,
  }) => {
    const calls = await signedIn({
      handle: (c) =>
        c.method === "POST" && c.path.endsWith("/chat")
          ? {
              status: 409,
              json: {
                error: { code: "repo_not_ready", message: "raw server text" },
              },
            }
          : undefined,
    });
    await page.goto("/repos/3/chat");
    await page
      .getByRole("textbox", { name: "Ask about this repo" })
      .fill("Hello?");
    await page.getByRole("button", { name: "Send" }).click();
    await expect(
      page.getByText("The answer could not be completed"),
    ).toBeVisible();
    await expect(page.getByText("raw server text")).toHaveCount(0);
    await page.waitForTimeout(1500);
    expect(
      calls.filter((c) => c.method === "POST" && c.path.endsWith("/chat")),
    ).toHaveLength(1);
  });
});

test.describe("files", () => {
  test("browses the tree with the keyboard and opens a file", async ({
    page,
    signedIn,
  }) => {
    await signedIn();
    await page.goto("/repos/3/files");
    const tree = page.getByRole("tree");
    await expect(tree).toBeVisible();
    await tree.getByRole("treeitem", { name: /app\// }).focus();
    await page.keyboard.press("ArrowRight"); // open the folder
    await page.keyboard.press("ArrowDown");
    await page.keyboard.press("ArrowDown"); // service.py
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/path=app%2Fservice\.py/);
    await expect(
      page.getByRole("region", { name: "app/service.py" }),
    ).toContainText("def order_total");
  });

  test("selecting lines updates the address and the highlight, and the link can be copied", async ({
    page,
    context,
    signedIn,
    browserName,
  }) => {
    test.skip(
      browserName !== "chromium",
      "clipboard permissions are Chromium only",
    );
    await signedIn();
    await context.grantPermissions(["clipboard-read", "clipboard-write"], {
      origin: "http://localhost:3100",
    });
    await page.goto("/repos/3/files?path=app%2Fservice.py");
    const region = page.getByRole("region", { name: "app/service.py" });
    await expect(region).toContainText("def order_total");

    await page.getByRole("textbox", { name: "Lines" }).fill("8-13");
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/#L8-L13$/);
    await expect(region.locator("[data-cited]")).toHaveCount(6);

    await page.getByRole("button", { name: "Copy link to L8-L13" }).click();
    await expect(page.getByText("Link copied to lines 8 to 13.")).toBeVisible();
    expect(await page.evaluate(() => navigator.clipboard.readText())).toMatch(
      /\/repos\/3\/files\?path=app%2Fservice\.py#L8-L13$/,
    );
  });

  test("a link with lines opens on those lines", async ({ page, signedIn }) => {
    await signedIn();
    await page.goto("/repos/3/files?path=app%2Fservice.py#L16-L19");
    const region = page.getByRole("region", { name: "app/service.py" });
    await expect(region.locator("[data-cited]")).toHaveCount(4);
  });

  test("explains a file only when asked", async ({ page, signedIn }) => {
    const calls = await signedIn();
    await page.goto("/repos/3/files?path=app%2Fservice.py");
    await expect(
      page.getByRole("region", { name: "app/service.py" }),
    ).toBeVisible();
    expect(calls.some((c) => c.path.endsWith("/explain"))).toBe(false);
    await page.getByRole("button", { name: "Explain file" }).click();
    await expect(page.getByText("AI explanation")).toBeVisible();
    await expect(
      page.getByText("This module prices an order with"),
    ).toBeVisible();
  });
});

test.describe("graph and analysis", () => {
  test("selects a box and expands a folder into files", async ({
    page,
    signedIn,
  }) => {
    const calls = await signedIn();
    await page.goto("/repos/3/graph");
    const app = page.getByRole("button", { name: "app/ Python, 5 files" });
    await app.focus();
    await page.keyboard.press("Enter");
    await expect(
      page.getByRole("status").filter({ hasText: "imported by" }),
    ).toContainText("uses fastapi");
    await page.getByRole("button", { name: "Expand into files" }).click();
    await expect(page).toHaveURL(/expand=app/);
    await expect
      .poll(() =>
        calls.some(
          (c) => c.path.endsWith("/graph") && c.query.get("expand") === "app",
        ),
      )
      .toBe(true);
  });

  test("re-runs the analysis and shows that it is running", async ({
    page,
    signedIn,
  }) => {
    let running = false;
    const calls = await signedIn({
      handle: (c) => {
        if (c.method === "POST" && c.path.endsWith("/analysis")) {
          running = true;
          return {
            status: 202,
            json: {
              repo_id: 3,
              run: { state: "running", started_at: new Date().toISOString() },
            },
          };
        }
        if (running && c.method === "GET" && c.path.endsWith("/analysis")) {
          return {
            json: {
              ...analysis,
              run: { state: "running", started_at: new Date().toISOString() },
            },
          };
        }
        return undefined;
      },
    });
    await page.goto("/repos/3/analysis");
    await page.getByRole("button", { name: "Re-run analysis" }).click();
    expect(running).toBe(true);
    await expect(
      page.getByText("Analysis is running", { exact: true }),
    ).toBeVisible();
    expect(
      calls.filter((c) => c.method === "POST" && c.path.endsWith("/analysis")),
    ).toHaveLength(1);
  });
});

test.describe("embedding progress", () => {
  const PAUSE =
    "Paused: the free daily AI limit for search is used up. You can browse the code now; it resumes automatically in about 1 hour 12 minutes (around 14:12 UTC).";
  const job = (over: object) => ({
    id: 30,
    repo_id: 3,
    stage: "embedding" as const,
    progress: 88,
    error_code: null,
    error: null,
    too_large: false,
    chunks_total: 1803,
    chunks_keyword_only: 903,
    chunks_capped: 84,
    chunks_embedded: 412,
    chunks_to_embed: 900,
    ...over,
  });
  const stream = (embedded: number, paused: boolean) =>
    `event: progress\ndata: ${JSON.stringify({
      stage: "embedding",
      progress: 88,
      error_code: paused ? "waiting_for_quota" : null,
      error: paused ? PAUSE : null,
      chunks_embedded: embedded,
      chunks_to_embed: 900,
    })}\n\n`;
  const handle =
    (paused: boolean, streamed: number) =>
    (call: { method: string; path: string }) => {
      if (call.method === "GET" && call.path === "/api/v1/repos/3")
        return {
          json: repo({
            status: "ready",
            job: job(
              paused ? { error_code: "waiting_for_quota", error: PAUSE } : {},
            ),
          }),
        };
      if (call.path === "/api/v1/jobs/30/events")
        return {
          type: "text/event-stream",
          body: stream(streamed, paused),
        };
      return undefined;
    };

  test("a daily-limit pause says so, when it resumes, and is not an error", async ({
    page,
    signedIn,
  }) => {
    await signedIn({ handle: handle(true, 412) });
    await page.goto("/repos/3");

    await expect(page.getByRole("progressbar")).toHaveAttribute(
      "aria-valuetext",
      "Embedding paused for quota, 412 of 900 chunks, 88%",
    );
    await expect(
      page.getByText(/free daily AI limit for search is used up/),
    ).toBeVisible();
    await expect(page.getByText(/around 14:12 UTC/)).toBeVisible();
    await expect(page.getByText("412 of 900 chunks embedded")).toBeVisible();
    await expect(
      page.getByText(/Search by meaning covers 900 of 1,803 chunks/),
    ).toBeVisible();
    await expect(page.locator("main").getByRole("alert")).toHaveCount(0); // A pause is not an error

    expect(await scrollsSideways(page)).toBe(false);
    await expectNoViolations(page, "embedding paused");
  });

  test("the count moves with the stream and the page below it does not", async ({
    page,
    signedIn,
  }) => {
    await signedIn({ handle: handle(false, 450) });
    await page.goto("/repos/3");

    const count = page.getByText("450 of 900 chunks embedded");
    await expect(count).toBeVisible();
    await expect(page.getByRole("progressbar")).toHaveAttribute(
      "aria-valuetext",
      "Embedding, 450 of 900 chunks, 88%",
    );
    // The tabs must not move, even for a much longer number.
    const tabs = page.getByRole("navigation", { name: "Repository sections" });
    const before = await tabs.boundingBox();
    await count.evaluate((node) => {
      node.textContent = "123,456 of 654,321 chunks embedded";
    });
    const after = await tabs.boundingBox();
    expect(before).not.toBeNull();
    expect(after?.y).toBe(before?.y);

    expect(await scrollsSideways(page)).toBe(false);
    await expectNoViolations(page, "embedding in progress");
  });
});
