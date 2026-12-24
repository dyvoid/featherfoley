// Studio edit page: the transport's Loop toggle, rule P8.
// Spec: docs/testing/keyboard-contract.md
import type { Page } from "@playwright/test";
import {
  expect,
  openPage,
  openStudio,
  playheadWraps,
  showTab,
  studioFront,
  studioPlayButton,
  test,
  usesSplitBackend,
} from "./fixtures";

usesSplitBackend();

const loopToggle = (page: Page) =>
  studioFront(page).locator(".sfx-tp-pill").getByRole("button", { name: "Loop", exact: true });

test.describe("Studio edit page, Loop toggle", () => {
  test.use({ apiOptions: { audioSeconds: 1 } });

  test.beforeEach(async ({ app }) => {
    await openStudio(app);
  });

  test("P8 with Loop on, preview repeats past the end of the sound", async ({ app }) => {
    await loopToggle(app).click();
    await expect(loopToggle(app)).toHaveAttribute("aria-pressed", "true");
    await app.keyboard.press("Space");
    await expect(studioPlayButton(app)).toHaveClass(/playing/);
    await playheadWraps(app);
    await expect(studioPlayButton(app)).toHaveClass(/playing/);

    // Switching it off while playing lets it run out and stop.
    await loopToggle(app).click();
    await expect(studioPlayButton(app)).not.toHaveClass(/playing/, { timeout: 3000 });
  });

  test("P8 without Loop, preview stops at the end", async ({ app }) => {
    await app.keyboard.press("Space");
    await expect(studioPlayButton(app)).toHaveClass(/playing/);
    await expect(studioPlayButton(app)).not.toHaveClass(/playing/, { timeout: 3000 });
  });

  test("P8 the edit page has one Loop setting, kept across the Edit and Create tabs", async ({
    app,
  }) => {
    await loopToggle(app).click();
    await showTab(app, "Create");
    await expect(loopToggle(app)).toHaveAttribute("aria-pressed", "true");
    await showTab(app, "Edit");
    await expect(loopToggle(app)).toHaveAttribute("aria-pressed", "true");
  });

  test("P8 the Loop page has no toggle and always repeats the loop", async ({ app }) => {
    await openPage(app, "loop");
    await expect(loopToggle(app)).toHaveCount(0);
    await app.keyboard.press("Space");
    await expect(studioPlayButton(app)).toHaveClass(/playing/);
    await playheadWraps(app);
    await expect(studioPlayButton(app)).toHaveClass(/playing/);
  });
});
