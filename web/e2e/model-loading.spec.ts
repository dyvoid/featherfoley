// The banner while a search is slow or waits on the search model. Rule L22.
// Spec: docs/testing/keyboard-contract.md
import type { Page } from "@playwright/test";
import { READY_MODEL, expect, row, test } from "./fixtures";

const searchBox = (page: Page) => page.getByLabel("Search sounds");
const banner = (page: Page) =>
  page.getByRole("status").filter({ hasText: "Loading the search model" });
const searching = (page: Page) =>
  page.getByRole("status").filter({ hasText: "Searching the library" });

test.describe("search waiting on the model", () => {
  test("L22 a slow search while the model loads shows the banner, then the results", async ({
    app,
    api,
  }) => {
    api.opts.searchDelayMs = 1500;
    api.opts.model = { ...READY_MODEL, state: "loading", device: null };
    await searchBox(app).fill("thunder");
    await searchBox(app).press("Enter");
    await expect(banner(app)).toBeVisible();
    await expect(app.locator(".sfx-results-list")).toHaveClass(/is-waiting/);
    // Earlier results stay on screen underneath.
    await expect(row(app, 0)).toBeVisible();

    api.opts.model = { ...READY_MODEL };
    await expect(banner(app)).toHaveCount(0, { timeout: 5000 });
    await expect(app.locator(".sfx-results-list")).not.toHaveClass(/is-waiting/);
  });

  test("L22 a quick search never asks about the model", async ({ app, api }) => {
    await searchBox(app).fill("rain");
    await searchBox(app).press("Enter");
    await expect(row(app, 0)).toBeVisible();
    await app.waitForTimeout(600);
    expect(api.callsTo("GET /api/model")).toHaveLength(0);
    await expect(banner(app)).toHaveCount(0);
  });

  test("L22 a slow search with the model loaded says it is searching", async ({ app, api }) => {
    api.opts.searchDelayMs = 2500;
    await searchBox(app).fill("wind");
    await searchBox(app).press("Enter");
    await expect(searching(app)).toBeVisible();
    await expect(banner(app)).toHaveCount(0);
    await expect(app.locator(".sfx-results-list")).toHaveClass(/is-waiting/);
    await expect(row(app, 0)).toBeVisible();
    await expect(searching(app)).toHaveCount(0, { timeout: 5000 });
    await expect(app.locator(".sfx-results-list")).not.toHaveClass(/is-waiting/);
  });

  test("L22 the bar shows when the model check never answers", async ({ app, api }) => {
    await app.route("**/api/model", () => {});
    api.opts.searchDelayMs = 2500;
    await searchBox(app).fill("wind");
    await searchBox(app).press("Enter");
    await expect(searching(app)).toBeVisible();
    await expect(searching(app)).toHaveCount(0, { timeout: 5000 });
  });

  test("L22 a slow search that fails drops the bar and says why", async ({ app }) => {
    await app.route("**/api/search", async (route) => {
      await new Promise((r) => setTimeout(r, 1800));
      await route.abort("connectionreset");
    });
    await searchBox(app).fill("wind");
    await searchBox(app).press("Enter");
    await expect(searching(app)).toBeVisible();
    await expect(app.getByText(/Search failed/)).toBeVisible({ timeout: 5000 });
    await expect(searching(app)).toHaveCount(0);
    await expect(app.locator(".sfx-results-list")).not.toHaveClass(/is-waiting/);
    await expect(row(app, 0)).toBeVisible();
  });
});
