import {
  addModule,
  expect,
  openPage,
  openStudio,
  studioPlayButton,
  test,
} from "./fixtures";

test.describe("Studio, Seamless Loop candidates", () => {
  test.use({ apiOptions: { audioSeconds: 6 } });

  test("switching to a candidate outside the playing loop keeps looping", async ({ app }) => {
    await openStudio(app);
    await openPage(app, "loop");
    await app.keyboard.press("f");
    const chips = app.locator(".sfx-candidate-chip");
    await expect(chips.nth(1)).toBeVisible({ timeout: 15_000 });

    // Play the latest-starting candidate, then pick the earliest-starting one,
    // whose start lies before the region that is playing.
    await chips.last().click();
    await studioPlayButton(app).click();
    await expect(studioPlayButton(app)).toHaveClass(/playing/);
    await app.waitForTimeout(500);
    await chips.first().click();

    // Falling back to file playback would run to the end (~5.6 s) and stop.
    await app.waitForTimeout(6_500);
    await expect(studioPlayButton(app)).toHaveClass(/playing/);
  });
});

test.describe("Studio, loop search on the backend", () => {
  test.use({ apiOptions: { audioSeconds: 6 } });

  test("searches the edited sound, with the page's settings", async ({ app, api }) => {
    await openStudio(app);
    await addModule(app, "Gain");
    await openPage(app, "loop");
    await app.keyboard.press("f");
    await expect(app.locator(".sfx-candidate-chip").first()).toBeVisible({ timeout: 15_000 });
    const req = api.fx.loopSearches.at(-1);
    expect(req?.mode).toBe("pairs");
    expect(req?.min_length_s).toBe(1.5);
    expect(req?.window_ms).toBe(400);
    expect(req?.chain.modules?.map((m) => m.type)).toEqual(["gain"]);
  });

  test("Match End keeps the end marker and sends it", async ({ app, api }) => {
    await openStudio(app);
    await openPage(app, "loop");
    await app.getByRole("group", { name: "Search strategy" }).getByRole("button", { name: "Match End (E)" }).click();
    await app.keyboard.press("f");
    await expect(app.locator(".sfx-candidate-chip").first()).toBeVisible({ timeout: 15_000 });
    const req = api.fx.loopSearches.at(-1);
    expect(req?.mode).toBe("fixed_end");
    expect(req?.loop_end).toBe(6 * 44100);
  });

  test("no suggestions: the reason shows and no chip appears", async ({ app }) => {
    await openStudio(app);
    await openPage(app, "loop");
    await app.getByLabel("Min loop length (s)").fill("10");
    await app.getByRole("button", { name: /Find Loops/ }).click();
    // Said where the suggestions would be, not only in the status bar.
    const none = app.locator(".sfx-candidate-none");
    await expect(none).toHaveText("No loops found. The sound is shorter than the minimum loop length.");
    await expect(app.locator(".sfx-candidate-chip")).toHaveCount(0);
  });
});
