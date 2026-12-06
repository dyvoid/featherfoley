import { expect, makeHit, row, test } from "./fixtures";

const LEVELS = [4, 3, 2, 1, 0];

async function answerWith(
  page: import("@playwright/test").Page,
  hits: ReturnType<typeof makeHit>[],
): Promise<void> {
  await page.route("**/api/search", (route) =>
    route.fulfill({ json: { results: hits, count: hits.length, total: hits.length, offset: 0 } }),
  );
  await page.getByLabel("Search sounds").fill("steady rain");
  await page.keyboard.press("Enter");
  await expect(row(page, 0)).toContainText("rain-1.wav");
}

test("a text result shows its match strength as lit bars, not a percentage", async ({ app }) => {
  const hits = LEVELS.map((lv, i) =>
    makeHit(i, { filename: `rain-${i + 1}.wav`, match_level: lv, close_match: lv >= 2, clap_score: 0.3 }),
  );
  await answerWith(app, hits);
  for (const [i, lv] of LEVELS.entries()) {
    const strength = row(app, i).locator(".sfx-strength");
    await expect(strength.locator(".sfx-strength-bar.on")).toHaveCount(lv);
    await expect(strength).toHaveAttribute("role", "img");
    await expect(strength).toHaveAttribute("aria-label", /match/i);
  }
  await expect(row(app, 0)).not.toContainText("%");
  await expect(app.locator(".sfx-match-notice")).toHaveCount(0);
});

test("the list says so once when no result is a close match", async ({ app }) => {
  const hits = [1, 0, 0].map((lv, i) =>
    makeHit(i, { filename: `rain-${i + 1}.wav`, match_level: lv, close_match: false, clap_score: 0.05 }),
  );
  await answerWith(app, hits);
  await expect(app.locator(".sfx-match-notice")).toHaveText(
    "No close matches, showing the nearest sounds",
  );
  await expect(app.locator(".sfx-match-notice")).toHaveCount(1);
  // The ranking is untouched: same rows in the same order.
  await expect(row(app, 0)).toContainText("rain-1.wav");
  await expect(row(app, 2)).toContainText("rain-3.wav");
});

test("a name match keeps the notice away and shows no bars", async ({ app }) => {
  const hits = [
    makeHit(0, { filename: "rain-1.wav", match_level: 0, close_match: false, clap_score: 0.02 }),
    makeHit(1, {
      filename: "rain-2.wav",
      match_level: null,
      close_match: null,
      clap_score: null,
      bm25_score: 3.2,
      has_match: false,
    }),
  ];
  await answerWith(app, hits);
  await expect(app.locator(".sfx-match-notice")).toHaveCount(0);
  await expect(row(app, 1)).toContainText("name match");
  await expect(row(app, 1).locator(".sfx-strength")).toHaveCount(0);
});

test("find similar shows the same bars and notice", async ({ app, api }) => {
  void api;
  await app.route("**/api/similar/**", (route) =>
    route.fulfill({
      json: {
        results: [0, 1].map((i) =>
          makeHit(i, { filename: `like-${i + 1}.wav`, match_level: 1, close_match: false }),
        ),
      },
    }),
  );
  await row(app, 0).hover();
  await row(app, 0).getByRole("button", { name: /similar/i }).click();
  await expect(row(app, 0)).toContainText("like-1.wav");
  await expect(row(app, 0).locator(".sfx-strength-bar.on")).toHaveCount(1);
  await expect(app.locator(".sfx-match-notice")).toHaveCount(1);
});
