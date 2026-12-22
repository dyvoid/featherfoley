import type { Page } from "@playwright/test";
import {
  addModule,
  expect,
  openPage,
  openStudio,
  playheadAdvances,
  playheadWraps,
  studioFront,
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
    await playheadAdvances(app);
    await chips.first().click();

    // Falling back to file playback would run to the end (~5.6 s) and stop without coming round
    // again: the first jump back may be the switch itself, the second is the loop.
    await playheadWraps(app, 2, 15_000);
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

  test("Match end keeps the end marker and sends it", async ({ app, api }) => {
    await openStudio(app);
    await openPage(app, "loop");
    await app.getByRole("group", { name: "Search strategy" }).getByRole("button", { name: "Match end (E)" }).click();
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
    await app.getByRole("button", { name: /Find loops/ }).click();
    // Said where the suggestions would be, not only in the status bar.
    const none = app.locator(".sfx-candidate-none");
    await expect(none).toHaveText("No loops found. The sound is shorter than the minimum loop length.");
    await expect(app.locator(".sfx-candidate-chip")).toHaveCount(0);
  });
});

test.describe("Studio, blend placement needs room", () => {
  test.use({ apiOptions: { audioSeconds: 6 } });

  const placement = (app: Page, name: string) =>
    app.getByRole("group", { name: "Blend placement" }).getByRole("button", { name, exact: true });

  test("a placement without room is greyed out in place, and the one in use is highlighted", async ({
    app,
  }) => {
    await openStudio(app);
    await openPage(app, "loop");
    // The whole sound loops: no audio before S or after E.
    for (const name of ["Pre-roll", "Post-roll"]) {
      await expect(placement(app, name)).toHaveAttribute("aria-disabled", "true");
      await expect(placement(app, name)).toHaveAttribute("title", /No room/);
      await placement(app, name).click({ force: true }); // aria-disabled: a click must do nothing
      await expect(placement(app, "Auto")).toHaveAttribute("aria-pressed", "true");
    }

    // A loop that ends at the end of the sound but starts later: Pre-roll fits, Post-roll not.
    await app.keyboard.press("f");
    await expect(app.locator(".sfx-candidate-chip").first()).toBeVisible({ timeout: 15_000 });
    await expect(placement(app, "Pre-roll")).not.toHaveAttribute("aria-disabled", "true");
    await expect(placement(app, "Post-roll")).toHaveAttribute("aria-disabled", "true");
    await placement(app, "Pre-roll").click();
    await expect(placement(app, "Pre-roll")).toHaveAttribute("aria-pressed", "true");
    await expect(app.locator(".sfx-hud-pill.fade")).toContainText("Pre-roll");
  });
});

test.describe("Studio, loop baked on the backend", () => {
  test("a marker drag asks one request at a time; the loop to play comes snapped once it settles", async ({
    app,
    api,
  }) => {
    await openStudio(app);
    await openPage(app, "loop");
    await expect(app.getByTitle("Loop seam continuity score")).toContainText("%");
    await expect.poll(() => api.fx.loopCalls.some((c) => c.audio)).toBe(true);

    api.fx.loopDelayMs = 100;
    api.fx.loopMaxInFlight = 0;
    const before = api.fx.loopCalls.length;
    const wave = studioFront(app).locator(".sfx-editor-wave-canvas");
    const box = await wave.boundingBox();
    if (!box) throw new Error("no waveform");
    // The 10 s test file, fitted: the view runs from -2% to 102% of its length.
    const xAt = (s: number) => box.x + ((s / 10 + 0.02) / 1.04) * box.width;
    const y = box.y + box.height / 2;
    await app.mouse.move(xAt(0), y);
    await app.mouse.down();
    await app.mouse.move(xAt(3), y, { steps: 30 });
    await app.mouse.up();

    const settled = () => {
      const c = api.fx.loopCalls.at(-1);
      return Boolean(c?.audio && c.answer);
    };
    await expect.poll(settled).toBe(true);
    const calls = api.fx.loopCalls.slice(before);
    expect(api.fx.loopMaxInFlight).toBe(1);
    // Most of the drag's positions were replaced while a request ran and never sent.
    expect(calls.length).toBeLessThan(20);
    expect(calls.some((c) => c.snap)).toBe(true);
    // The backend snapped the start: the 440 Hz sine rises through zero there, the S pill shows
    // it, and the loop that plays is that one.
    const start = calls[calls.length - 1].answer?.start ?? -1;
    const period = 44100 / 440;
    const cycles = start / period;
    expect(Math.abs(cycles - Math.round(cycles)) * period).toBeLessThan(2);
    expect(start / 44100).toBeCloseTo(3, 1);
    await expect(app.locator("span.sfx-hud-pill.start")).toContainText(`${(start / 44100).toFixed(3)}s`);
    await app.waitForTimeout(300);
    expect(api.fx.loopCalls.at(-1)?.answer?.start).toBe(start); // settled: nothing asked since
  });

  test("Play before the loop is baked waits for the bake, then plays; Space stops it", async ({ app, api }) => {
    api.fx.loopDelayMs = 400;
    await openStudio(app);
    await openPage(app, "loop");
    await app.keyboard.press("Space");
    await expect(studioPlayButton(app)).toHaveClass(/playing/);
    await expect.poll(() => api.fx.loopCalls.some((c) => c.audio && c.answer)).toBe(true);
    await playheadAdvances(app, 0.5);
    await expect(studioPlayButton(app)).toHaveClass(/playing/);
    await app.keyboard.press("Space");
    await expect(studioPlayButton(app)).not.toHaveClass(/playing/);
  });

  test("a failed bake leaves Play off", async ({ app, api }) => {
    await openStudio(app);
    await app.route("**/api/fx/loop**", (r) =>
      r.fulfill({ status: 500, contentType: "application/json", body: '{"detail":"boom"}' })
    );
    await openPage(app, "loop");
    await app.keyboard.press("Space");
    await expect(studioPlayButton(app)).not.toHaveClass(/playing/);
    const toast = app.getByRole("alert");
    await expect(toast).toContainText("Loop failed");
    await expect(toast).toContainText("boom");
    expect(api.fx.loopCalls).toHaveLength(0);
  });

  test("a suggestion applied again with Snap on keeps its snapped markers", async ({ app, api }) => {
    await openStudio(app);
    await openPage(app, "loop");
    await app.keyboard.press("f");
    const chip = app.locator(".sfx-candidate-chip").first();
    await expect(chip).toBeVisible({ timeout: 15_000 });
    const s = app.locator("span.sfx-hud-pill.start");
    await chip.click();
    await expect.poll(() => api.fx.loopCalls.at(-1)?.answer !== undefined && api.fx.loopCalls.at(-1)?.audio).toBe(true);
    const snapped = await s.textContent();
    await app.locator(".sfx-candidate-chip").nth(1).click();
    await expect(s).not.toHaveText(snapped ?? "");
    await chip.click();
    await expect(s).toHaveText(snapped ?? "");
    await app.waitForTimeout(400);
    await expect(s).toHaveText(snapped ?? "");
  });
});
