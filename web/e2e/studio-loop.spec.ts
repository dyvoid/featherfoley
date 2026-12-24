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
  usesSplitBackend,
} from "./fixtures";

usesSplitBackend();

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

  test("suggestions show rank and length, no match score", async ({ app }) => {
    await openStudio(app);
    await openPage(app, "loop");
    await app.keyboard.press("f");
    const chip = app.locator(".sfx-candidate-chip").first();
    await expect(chip).toHaveText(/^#1\s*\d+\.\d{2}s$/);
    await expect(app.getByText(/Applied loop suggestion #1\/\d+ \(\d+\.\d{2}s\)/)).toBeVisible();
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

test.describe("Studio, the adaptive crossfade (ADR 0041)", () => {
  // Low enough that bringing the sides into phase moves a marker by several ms.
  test.use({ apiOptions: { audioFreqHz: 70 } });

  const startPill = (app: Page) => studioFront(app).locator("span.sfx-hud-pill.start");
  const level = (app: Page) => app.getByTitle("Largest level change through the crossfade");
  const slider = (app: Page) => app.getByRole("slider", { name: "Crossfade (ms)", exact: true });
  const startOf = async (app: Page) =>
    Number(/S (\d+\.\d+)s/.exec((await startPill(app).textContent()) ?? "")?.[1]);
  const xAt = async (app: Page, s: number) => {
    const box = await studioFront(app).locator(".sfx-editor-wave-canvas").boundingBox();
    if (!box) throw new Error("no waveform");
    return { x: box.x + ((s / 10 + 0.02) / 1.04) * box.width, y: box.y + box.height / 2 };
  };

  test("the page has no curve choice, and Level shows only with a crossfade", async ({ app, api }) => {
    await openStudio(app);
    await openPage(app, "loop");
    await expect(level(app)).toHaveText(/^Level [+-]?\d+\.\d dB$/);
    await expect(app.getByText("Fade curve")).toHaveCount(0);
    await slider(app).focus();
    await app.keyboard.press("Home");
    await expect(app.getByLabel("Crossfade (ms) value")).toHaveValue("0");
    await expect(level(app)).toHaveCount(0);
    await expect(app.getByTitle("Loop seam continuity score")).toContainText("%");
    expect(api.fx.loopCalls.every((c) => !("curve" in c.spec))).toBe(true);
  });

  test("mouse: dragging the crossfade moves the marker once, then it stays", async ({ app, api }) => {
    await openStudio(app);
    await openPage(app, "loop");
    await expect(level(app)).toBeVisible();
    await app.locator("label", { hasText: /snap/i }).first().click(); // Snap off: only aligning moves it
    const from = await xAt(app, await startOf(app));
    const to = await xAt(app, 3);
    await app.mouse.move(from.x, from.y);
    await app.mouse.down();
    await app.mouse.move(to.x, to.y, { steps: 5 });
    await app.mouse.up();
    await expect.poll(() => api.fx.loopCalls.at(-1)?.audio && !!api.fx.loopCalls.at(-1)?.answer).toBe(true);
    const set = api.fx.loopCalls.filter((c) => c.align).at(-1)?.start ?? -1;

    const box = await slider(app).boundingBox();
    if (!box) throw new Error("no slider");
    const y = box.y + box.height / 2;
    await app.mouse.move(box.x + box.width * 0.08, y);
    await app.mouse.down();
    const seen = new Set<number>();
    for (let i = 1; i <= 12; i++) {
      await app.mouse.move(box.x + box.width * (0.08 + i * 0.03), y);
      await app.waitForTimeout(60);
      seen.add(await startOf(app));
    }
    await app.mouse.up();
    await app.waitForTimeout(500);
    seen.add(await startOf(app));
    // Every request asked from where the marker was set, and every answer put it within reach.
    const calls = api.fx.loopCalls.filter((c) => c.align && c.answer);
    expect(calls.at(-1)?.start).toBe(set);
    expect(calls.at(-1)?.snap).toBe(false);
    for (const s of seen) expect(Math.abs(s * 44100 - set)).toBeLessThanOrEqual(0.0255 * 44100);
    expect(Math.max(...seen) - Math.min(...seen)).toBeLessThan(0.002);
    const count = api.fx.loopCalls.length;
    await app.waitForTimeout(400);
    expect(api.fx.loopCalls.length).toBe(count); // settled: nothing asked since
    await expect(level(app)).toHaveText(/^Level [+-]?0\.\d dB$/);
  });

  test("keys: a nudged marker stays exactly where it is put; a new crossfade aligns it", async ({ app, api }) => {
    await openStudio(app);
    await openPage(app, "loop");
    await expect(level(app)).toBeVisible();
    const before = await startOf(app);
    for (let i = 0; i < 3; i++) await app.keyboard.press("Shift+ArrowRight");
    await expect.poll(() => startOf(app)).toBeCloseTo(before + 0.03, 3);
    await app.waitForTimeout(500);
    expect(await startOf(app)).toBeCloseTo(before + 0.03, 3);
    expect(api.fx.loopCalls.at(-1)?.align).toBe(false);

    await slider(app).focus();
    for (let i = 0; i < 4; i++) await app.keyboard.press("ArrowRight");
    await expect.poll(() => api.fx.loopCalls.some((c) => c.align && c.spec.fade_ms === 370)).toBe(true);
    await app.waitForTimeout(500);
    const placed = await startOf(app);
    expect(Math.abs(placed - (before + 0.03))).toBeLessThanOrEqual(0.0255);
    await app.waitForTimeout(400);
    expect(await startOf(app)).toBe(placed);
  });

  test("opening the page is not an edit, though aligning moves the start", async ({ app, api }) => {
    await openStudio(app);
    await openPage(app, "loop");
    await expect.poll(() => api.fx.loopCalls.some((c) => c.align && (c.answer?.start ?? 0) > 0)).toBe(true);
    await expect(level(app)).toBeVisible();

    await expect(app.getByLabel("has edits")).toHaveCount(0);
  });
});
