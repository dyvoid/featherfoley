// The search match in the Studio: shown on the edit page's waveform, the trim left alone until
// "Trim to match". The Library row's highlight rule decides when a match exists (matchRegion.ts).
import type { Page } from "@playwright/test";
import { expect, openStudio, statusbar, studioShell, test } from "./fixtures";

const trimStart = (page: Page) => studioShell(page).getByLabel("Trim start", { exact: true });
const trimEnd = (page: Page) => studioShell(page).getByLabel("Trim end", { exact: true });
const trimToMatch = (page: Page) => studioShell(page).getByRole("button", { name: "Trim to match" });
const fullLength = (page: Page) => studioShell(page).getByRole("button", { name: "Full length" });

test.describe("a long file with a search match", () => {
  test.use({
    apiOptions: {
      audioSeconds: 30,
      hit: { duration_s: 30, has_match: true, best_offset_s: 12, best_end_s: 22 },
    },
  });

  test("opens untrimmed; Trim to match trims to the match in one undo step", async ({ app }) => {
    await openStudio(app);
    await expect(trimStart(app)).toHaveValue("0.000s");
    await expect(trimEnd(app)).toHaveValue("30.000s");

    await trimToMatch(app).click();
    await expect(trimStart(app)).toHaveValue("12.000s");
    await expect(trimEnd(app)).toHaveValue("22.000s");
    await expect(statusbar(app)).toContainText("Trimmed to the search match");
    // Already trimmed to it: the button has nothing left to do.
    await expect(trimToMatch(app)).toHaveCount(0);

    await app.keyboard.press("Control+z");
    await expect(trimStart(app)).toHaveValue("0.000s");
    await expect(trimEnd(app)).toHaveValue("30.000s");
    await expect(trimToMatch(app)).toBeVisible();

    // Any other trim offers it again.
    await trimToMatch(app).click();
    await fullLength(app).click();
    await expect(trimEnd(app)).toHaveValue("30.000s");
    await expect(trimToMatch(app)).toBeVisible();
  });
});

test.describe("no match to show", () => {
  test.describe("a long file found without an audio match", () => {
    test.use({
      apiOptions: {
        audioSeconds: 30,
        hit: { duration_s: 30, has_match: false, best_offset_s: 0, best_end_s: 10 },
      },
    });
    test("has no Trim to match", async ({ app }) => {
      await openStudio(app);
      await expect(studioShell(app).getByRole("button", { name: "Trim silence" })).toBeVisible();
      await expect(trimToMatch(app)).toHaveCount(0);
    });
  });

  test("a short file has no Trim to match", async ({ app }) => {
    await openStudio(app);
    await expect(studioShell(app).getByRole("button", { name: "Trim silence" })).toBeVisible();
    await expect(trimToMatch(app)).toHaveCount(0);
  });
});
