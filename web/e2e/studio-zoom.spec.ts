// The waveform's zoom scrollbar (S30).
// Spec: docs/testing/keyboard-contract.md
import type { Page } from "@playwright/test";
import {
  expect,
  openPage,
  openStudio,
  studioFront,
  studioPlayButton,
  studioShell,
  test,
} from "./fixtures";

const bar = (page: Page) => studioFront(page).locator(".sfx-wave-scroll");
const thumb = (page: Page) => bar(page).locator(".sfx-wave-thumb");
const part = (page: Page, name: "start" | "pan" | "end") => bar(page).locator(`[data-part="${name}"]`);
const zoomIn = (page: Page) => studioFront(page).getByTitle("Zoom in (scroll up)").click();
const fit = (page: Page) => studioFront(page).getByTitle(/Fit entire file/).click();

/** The visible range in seconds, as the edges report it. */
async function range(page: Page): Promise<[number, number]> {
  const at = async (name: "start" | "end") =>
    Number(await part(page, name).getAttribute("aria-valuenow"));
  return [await at("start"), await at("end")];
}

async function box(page: Page, name: "start" | "pan" | "end") {
  const b = await part(page, name).boundingBox();
  if (!b) throw new Error(`no ${name}`);
  return { x: b.x + b.width / 2, y: b.y + b.height / 2 };
}

async function drag(page: Page, name: "start" | "pan" | "end", dx: number): Promise<void> {
  const from = await box(page, name);
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move(from.x + dx, from.y, { steps: 5 });
  await page.mouse.up();
}

test.describe("waveform zoom scrollbar", () => {
  test.beforeEach(async ({ app }) => {
    await openStudio(app);
  });

  test("S30 hidden at full view; zooming shows it without resizing the waveform", async ({ app }) => {
    const wave = studioFront(app).locator(".sfx-editor-wave-canvas");
    const before = await wave.boundingBox();
    await expect(bar(app)).toBeHidden();
    await zoomIn(app);
    await expect(bar(app)).toBeVisible();
    expect(await wave.boundingBox()).toEqual(before);
    await fit(app);
    await expect(bar(app)).toBeHidden();

    await wave.hover();
    await app.mouse.wheel(0, -600);
    await expect(bar(app)).toBeVisible();
    await app.mouse.wheel(0, 2000);
    await expect(bar(app)).toBeHidden();
  });

  test("S30 dragging the thumb pans, dragging an edge zooms, the track pages", async ({ app }) => {
    await zoomIn(app);
    await zoomIn(app);
    await zoomIn(app);
    const [s0, e0] = await range(app);
    const track = (await bar(app).boundingBox())!;
    const w0 = (await thumb(app).boundingBox())!.width;

    await drag(app, "pan", 40);
    const [s1, e1] = await range(app);
    expect(s1).toBeGreaterThan(s0);
    expect(e1 - s1).toBeCloseTo(e0 - s0, 2);

    await drag(app, "end", 60);
    const [s2, e2] = await range(app);
    expect(s2).toBeCloseTo(s1, 2);
    expect(e2).toBeGreaterThan(e1);
    expect((await thumb(app).boundingBox())!.width).toBeGreaterThan(w0);

    await drag(app, "start", 30);
    const [s3, e3] = await range(app);
    expect(s3).toBeGreaterThan(s2);
    expect(e3).toBeCloseTo(e2, 2);

    // Waveform drag-to-pan moves the thumb too.
    const left = (await thumb(app).boundingBox())!.x;
    const wave = (await studioFront(app).locator(".sfx-editor-wave-canvas").boundingBox())!;
    await app.mouse.move(wave.x + 100, wave.y + wave.height / 2);
    await app.mouse.down();
    await app.mouse.move(wave.x + 400, wave.y + wave.height / 2, { steps: 5 });
    await app.mouse.up();
    expect((await thumb(app).boundingBox())!.x).toBeLessThan(left);

    const [s4] = await range(app);
    await app.mouse.click(track.x + track.width - 2, track.y + track.height / 2);
    expect((await range(app))[0]).toBeGreaterThan(s4);

    // Both edges out to the ends is full view again.
    await drag(app, "start", -2000);
    await drag(app, "end", 2000);
    await expect(bar(app)).toBeHidden();
  });

  test("S30 keys pan and zoom, Escape blurs, and it stays while it has focus", async ({ app }) => {
    await zoomIn(app);
    await zoomIn(app);
    const trim = await studioShell(app).getByLabel("Trim start", { exact: true }).inputValue();
    await part(app, "pan").focus();
    const [s0, e0] = await range(app);
    await app.keyboard.press("ArrowRight");
    const [s1, e1] = await range(app);
    expect(s1 - s0).toBeCloseTo((e0 - s0) / 10, 2);
    expect(e1 - s1).toBeCloseTo(e0 - s0, 2);
    await app.keyboard.press("Home"); // the view, not playback
    expect((await range(app))[0]).toBe(0);
    await expect(studioPlayButton(app)).not.toHaveClass(/playing/);
    // The arrows did not nudge the trim marker.
    await expect(studioShell(app).getByLabel("Trim start", { exact: true })).toHaveValue(trim);

    await app.keyboard.press("Tab");
    await expect(part(app, "end")).toBeFocused();
    await app.keyboard.press("End");
    await app.keyboard.press("Shift+Tab");
    await app.keyboard.press("Shift+Tab");
    await expect(part(app, "start")).toBeFocused();
    await app.keyboard.press("Home");
    // Full view, still focused: it does not vanish under the keyboard.
    await expect(bar(app)).toBeVisible();
    await app.keyboard.press("ArrowRight");
    expect((await range(app))[0]).toBeGreaterThan(0);
    await app.keyboard.press("Space");
    await expect(studioPlayButton(app)).toHaveClass(/playing/);
    await app.keyboard.press("Space");

    await app.keyboard.press("Home");
    await app.keyboard.press("Escape");
    await expect(part(app, "start")).not.toBeFocused();
    await expect(bar(app)).toBeHidden();
  });

  test("S30 a mouse press leaves no focus behind", async ({ app }) => {
    await zoomIn(app);
    await part(app, "end").focus();
    await drag(app, "pan", 10);
    await expect(part(app, "end")).not.toBeFocused();
    await app.keyboard.press("Space");
    await expect(studioPlayButton(app)).toHaveClass(/playing/);
  });

  for (const page of ["loop", "split", "variations"] as const) {
    test(`S30 the ${page} page has it, and Escape on it does not close the page`, async ({ app }) => {
      await openPage(app, page);
      if (page === "variations") {
        await studioFront(app).locator(".sfx-editor-wave-canvas").hover();
        await app.mouse.wheel(0, -600);
      } else {
        await zoomIn(app);
      }
      await expect(bar(app)).toBeVisible();
      await part(app, "pan").focus();
      const [s0] = await range(app);
      await app.keyboard.press("ArrowRight");
      expect((await range(app))[0]).toBeGreaterThan(s0);
      await app.keyboard.press("Escape");
      await expect(studioShell(app)).toHaveAttribute("data-page", page);
      await app.keyboard.press("Escape");
      await expect(studioShell(app)).toHaveAttribute("data-page", "edit");
    });
  }
});
