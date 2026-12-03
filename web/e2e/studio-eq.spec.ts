// The EQ module's card: keyboard rules S14-S17 and S25, mouse rule P7.
// Spec: docs/testing/keyboard-contract.md
import type { Page } from "@playwright/test";
import {
  addModule,
  expect,
  keydownPrevented,
  moduleCard,
  openStudio,
  renderSettled,
  studioFront,
  studioPlayButton,
  test,
} from "./fixtures";

const node = (page: Page, band: string) => page.locator(`[data-band="${band}"]`);
const powerSwitch = (page: Page, name: string) =>
  page.getByRole("switch", { name: `${name} band on` });
/** The open band popover (one at a time). */
const popover = (page: Page) => page.locator(".sfx-eq-pop");
const bandButton = (page: Page, name: string) =>
  page.getByRole("button", { name: `Select ${name} band` });
const peak = (page: Page) => studioFront(page).locator(".sfx-signal-meters strong").first();
const tab = (page: Page, name: string) => page.getByRole("tab", { name, exact: true });

async function freqOf(page: Page, band: string): Promise<number> {
  return Number(await node(page, band).getAttribute("aria-valuenow"));
}

/** Type an exact value into the open popover's knob (Freq, Cutoff, Gain, Q) via its readout. */
async function typeValue(page: Page, knob: string, value: string): Promise<void> {
  await popover(page).getByRole("button", { name: `${knob} value, type to set` }).click();
  const input = popover(page).getByRole("textbox", { name: `${knob} value` });
  await input.fill(value);
  await input.press("Enter");
}

type Box = { x: number; y: number; width: number; height: number };
const overlaps = (a: Box, b: Box) =>
  a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;

test.describe("Studio, Tone & EQ", () => {
  test.beforeEach(async ({ app }) => {
    await openStudio(app);
    await addModule(app, "EQ");
    await app.locator(".sfx-eq-module").waitFor();
  });

  test("S14 arrows move a focused node in frequency and gain, PageUp/Down change Q", async ({
    app,
  }) => {
    await node(app, "mid").focus();
    await expect(popover(app)).toHaveAccessibleName("Mid band");
    const f0 = await freqOf(app, "mid");
    expect(await keydownPrevented(app, { key: "ArrowRight", code: "ArrowRight" })).toBe(true);
    expect(await freqOf(app, "mid")).toBeGreaterThan(f0);
    await app.keyboard.press("ArrowLeft");
    await app.keyboard.press("ArrowLeft");
    expect(await freqOf(app, "mid")).toBeLessThan(f0);

    await app.keyboard.press("ArrowUp");
    await app.keyboard.press("Shift+ArrowUp");
    await expect(node(app, "mid")).toHaveAttribute("aria-valuetext", /\+0\.6 dB, Q 1\.00/);
    await app.keyboard.press("PageUp");
    await expect(node(app, "mid")).toHaveAttribute("aria-valuetext", /Q 1\.12/);
    // Held arrows keep moving (auto-repeat).
    const f1 = await freqOf(app, "mid");
    for (let i = 0; i < 4; i++) await app.keyboard.down("ArrowRight");
    await app.keyboard.up("ArrowRight");
    expect(await freqOf(app, "mid")).toBeGreaterThan(f1 * 1.2);
  });

  test("S14 cut bands take Left/Right only; Up/Down are not handled", async ({ app }) => {
    await node(app, "hp").focus();
    expect(await keydownPrevented(app, { key: "ArrowUp", code: "ArrowUp" })).toBe(false);
    expect(await keydownPrevented(app, { key: "PageUp", code: "PageUp" })).toBe(false);
    const f0 = await freqOf(app, "hp");
    await app.keyboard.press("ArrowRight");
    expect(await freqOf(app, "hp")).toBeGreaterThan(f0);
  });

  test("S15 0 on a focused node resets it, like a double-click", async ({ app }) => {
    await node(app, "low").focus();
    await app.keyboard.press("ArrowUp");
    await app.keyboard.press("ArrowRight");
    await expect(node(app, "low")).toHaveAttribute("aria-valuetext", /\+0\.5 dB/);
    const f = await freqOf(app, "low");
    await app.keyboard.press("Digit0");
    await expect(node(app, "low")).toHaveAttribute("aria-valuetext", /0\.0 dB/);
    expect(await freqOf(app, "low")).toBe(f); // frequency kept

    await node(app, "hp").focus();
    await app.keyboard.press("ArrowRight");
    expect(await freqOf(app, "hp")).not.toBe(80);
    await node(app, "hp").dblclick();
    expect(await freqOf(app, "hp")).toBe(80);
  });

  test("S16 Studio shortcuts still work on a focused node", async ({ app }) => {
    await node(app, "mid").focus();
    await app.keyboard.press("Space");
    await expect(studioPlayButton(app)).toHaveClass(/playing/);
    await app.keyboard.press("Space");
    await expect(studioPlayButton(app)).not.toHaveClass(/playing/);
    await node(app, "mid").focus();
    await app.keyboard.press("c");
    await expect(tab(app, "Create")).toHaveAttribute("aria-selected", "true");
  });

  test("S17 presets menu: arrows move, Escape closes only the menu, Tab closes it", async ({
    app,
  }) => {
    const trigger = app.getByRole("button", { name: "Presets" });
    await trigger.focus();
    await app.keyboard.press("Enter");
    const items = app.getByRole("menuitem");
    await expect(items.first()).toBeFocused();
    await app.keyboard.press("ArrowDown");
    await expect(items.nth(1)).toBeFocused();
    await app.keyboard.press("End");
    await expect(items.last()).toBeFocused();
    await app.keyboard.press("ArrowDown");
    await expect(items.first()).toBeFocused();
    await app.keyboard.press("Escape");
    await expect(app.getByRole("menu")).toHaveCount(0);
    await expect(trigger).toBeFocused();
    await expect(tab(app, "Edit")).toHaveAttribute("aria-selected", "true");

    await app.keyboard.press("Enter");
    await expect(items.first()).toBeFocused();
    await app.keyboard.press("Tab");
    await expect(app.getByRole("menu")).toHaveCount(0);

    await trigger.focus();
    await app.keyboard.press("Enter");
    await app.keyboard.press("Enter"); // pick De-Rumble
    await expect(app.getByRole("menu")).toHaveCount(0);
    await expect(powerSwitch(app, "High-Pass")).toHaveAttribute("aria-checked", "true");
    expect(await freqOf(app, "hp")).toBe(110);
  });

  test("P7 the strip opens a band's popover and switches bands; the global switch bypasses the EQ", async ({
    app,
  }) => {
    await expect(popover(app)).toHaveCount(0);
    await bandButton(app, "High").click();
    await expect(popover(app)).toHaveAccessibleName("High band");
    await expect(bandButton(app, "High")).toHaveAttribute("aria-pressed", "true");
    // The power toggle switches a band without opening it.
    await powerSwitch(app, "Low-Pass").click();
    await expect(powerSwitch(app, "Low-Pass")).toHaveAttribute("aria-checked", "true");
    await expect(node(app, "lp")).toHaveClass(/\bon\b/);
    await expect(popover(app)).toHaveAccessibleName("High band");
    await powerSwitch(app, "Mid").click();
    await expect(node(app, "mid")).toHaveClass(/\boff\b/);
    // The popover's own toggle is the same switch.
    await popover(app).getByRole("switch", { name: "Band on" }).click();
    await expect(powerSwitch(app, "High")).toHaveAttribute("aria-checked", "true");
    // A second press on the band's name closes it.
    await bandButton(app, "High").click();
    await expect(popover(app)).toHaveCount(0);

    // The card's on/off switch is the module's: it bypasses all bands.
    const eqSwitch = moduleCard(app, "EQ").getByRole("switch", { name: "EQ on" });
    await eqSwitch.click();
    await expect(eqSwitch).toHaveAttribute("aria-checked", "false");
  });

  test("P7 the popover sits by its node, never covers it, and follows a drag", async ({ app }) => {
    for (const band of ["hp", "low", "mid", "high", "lp"]) {
      await node(app, band).click();
      await expect(popover(app)).toBeVisible();
      const p = (await popover(app).boundingBox())!;
      const n = (await node(app, band).boundingBox())!;
      const g = (await app.locator(".sfx-eq-graph").boundingBox())!;
      expect(overlaps(p, n), `${band} popover covers its node`).toBe(false);
      expect(p.x).toBeGreaterThanOrEqual(g.x - 0.5);
      expect(p.x + p.width).toBeLessThanOrEqual(g.x + g.width + 0.5);
    }
    // Hover alone opens nothing; a click on blank graph closes it.
    await app.mouse.click(5, 5);
    await expect(popover(app)).toHaveCount(0);
    const m = (await node(app, "mid").boundingBox())!;
    await app.mouse.move(m.x + m.width / 2, m.y + m.height / 2);
    await app.mouse.move(m.x + m.width / 2 + 200, m.y + m.height / 2 + 200);
    await expect(popover(app)).toHaveCount(0);

    // Drag the node: the popover moves with it and still leaves it uncovered.
    await app.mouse.move(m.x + m.width / 2, m.y + m.height / 2);
    await app.mouse.down();
    await expect(popover(app)).toBeVisible();
    const p0 = (await popover(app).boundingBox())!;
    await app.mouse.move(m.x + m.width / 2 + 90, m.y + m.height / 2 + 30, { steps: 6 });
    const p1 = (await popover(app).boundingBox())!;
    expect(p1.x).toBeGreaterThan(p0.x + 40);
    expect(overlaps(p1, (await node(app, "mid").boundingBox())!)).toBe(false);
    await app.mouse.up();
    await expect(popover(app)).toBeVisible();
  });

  test("S25 Tab goes from the node into its popover and on; Escape closes it from anywhere", async ({
    app,
  }) => {
    await node(app, "mid").focus();
    await expect(popover(app)).toHaveAccessibleName("Mid band");
    // Mid has no type choice: Band on, then the knobs (dial, value) in order.
    await app.keyboard.press("Tab");
    await expect(popover(app).getByRole("switch", { name: "Band on" })).toBeFocused();
    await app.keyboard.press("Shift+Tab");
    await expect(node(app, "mid")).toBeFocused();
    await expect(popover(app)).toHaveAccessibleName("Mid band");
    await app.keyboard.press("Tab");
    await app.keyboard.press("Tab");
    const freq = popover(app).getByRole("slider", { name: "Freq" });
    await expect(freq).toBeFocused();
    // Arrows on a knob move it (S7), not the node's own keys.
    const f0 = await freqOf(app, "mid");
    await app.keyboard.press("ArrowUp");
    expect(await freqOf(app, "mid")).toBeGreaterThan(f0);

    // Escape from inside: closes, focus back on the node, nothing else acts on it.
    await app.keyboard.press("Escape");
    await expect(popover(app)).toHaveCount(0);
    await expect(node(app, "mid")).toBeFocused();
    await expect(tab(app, "Edit")).toHaveAttribute("aria-selected", "true");
    await expect(moduleCard(app, "EQ")).toHaveClass(/\bselected\b/);

    // Escape on the node itself: closes, focus stays.
    await node(app, "low").focus();
    await expect(popover(app)).toHaveAccessibleName("Low band");
    await app.keyboard.press("Escape");
    await expect(popover(app)).toHaveCount(0);
    await expect(node(app, "low")).toBeFocused();

    // From the strip: closes, focus stays on the band's name.
    await bandButton(app, "High").focus();
    await app.keyboard.press("Enter");
    await expect(popover(app)).toHaveAccessibleName("High band");
    await app.keyboard.press("Escape");
    await expect(popover(app)).toHaveCount(0);
    await expect(bandButton(app, "High")).toBeFocused();
    // Tab from the strip name that opened it goes into the popover too.
    await app.keyboard.press("Enter");
    await app.keyboard.press("Tab");
    await expect(popover(app).getByRole("button", { name: "Bell" })).toBeFocused();
    await app.keyboard.press("Escape");
    await expect(popover(app)).toHaveCount(0);
    await expect(node(app, "high")).toBeFocused();

    // Typing a knob value: the first Escape cancels the typing only.
    await node(app, "mid").focus();
    await popover(app).getByRole("button", { name: "Gain value, type to set" }).click();
    await app.keyboard.type("6");
    await app.keyboard.press("Escape");
    await expect(popover(app)).toHaveAccessibleName("Mid band");
    await expect(node(app, "mid")).toHaveAttribute("aria-valuetext", /, 0\.0 dB/);
  });

  test("S25 Tab from the popover's last control goes on to the next node", async ({ app }) => {
    await node(app, "mid").focus();
    await popover(app).getByRole("button", { name: "Q value, type to set", exact: true }).focus();
    await app.keyboard.press("Tab");
    await expect(node(app, "high")).toBeFocused();
    await expect(popover(app)).toHaveAccessibleName("High band");
    // Focus leaving the card closes it.
    await app.getByRole("button", { name: "Presets" }).focus();
    await expect(popover(app)).toHaveCount(0);
  });

  test("P7 the audio follows typed values, a node drag and the band switch", async ({ app }) => {
    // The test tone is a 440 Hz sine: a Mid bell on it changes the peak level.
    const before = await peak(app).textContent();
    await bandButton(app, "Mid").click();
    await typeValue(app, "Freq", "1,200");
    expect(await freqOf(app, "mid")).toBe(1200);
    await typeValue(app, "Freq", "440");
    expect(await freqOf(app, "mid")).toBe(440);
    await typeValue(app, "Gain", "12");
    await expect(peak(app)).not.toHaveText(before ?? "");
    const boosted = Number((await peak(app).textContent())?.replace(/[^\d.-]/g, ""));

    // Drag the node down past 0 dB: the render lands on release at the latest.
    const b = (await node(app, "mid").boundingBox())!;
    await app.mouse.move(b.x + b.width / 2, b.y + b.height / 2);
    await app.mouse.down();
    await app.mouse.move(b.x + b.width / 2, b.y + b.height / 2 + 120, { steps: 6 });
    await app.mouse.up();
    await expect
      .poll(async () => Number((await peak(app).textContent())?.replace(/[^\d.-]/g, "")))
      .toBeLessThan(boosted - 6);
    await renderSettled(app); // later renders of the drag may still land
    const cut = await peak(app).textContent();

    await powerSwitch(app, "Mid").click();
    await expect(peak(app)).toHaveText(before ?? "");
    await powerSwitch(app, "Mid").click();
    await expect(peak(app)).toHaveText(cut ?? "");
  });

  test("P7 wheel over a bell node changes its Q", async ({ app }) => {
    const b = (await node(app, "mid").boundingBox())!;
    await app.mouse.move(b.x + b.width / 2, b.y + b.height / 2);
    await app.mouse.wheel(0, -100);
    await expect(node(app, "mid")).toHaveAttribute("aria-valuetext", /Q 1\.12/);
  });
});

test.describe("Studio, EQ graph of a low sample rate file", () => {
  test.use({ apiOptions: { audioSampleRate: 8000 } });

  test("the response stops at Nyquist: no images of a bell above it", async ({ app }) => {
    await openStudio(app);
    await addModule(app, "EQ");
    await app.locator(".sfx-eq-module").waitFor();
    await bandButton(app, "Mid").click();
    await typeValue(app, "Freq", "0.4k");
    await typeValue(app, "Gain", "12");
    // Without the fix the bell's images (8 kHz ± 400 Hz, 16 kHz ± 400 Hz) reach +12 dB.
    const curvePixelsAboveNyquist = await app.locator(".sfx-eq-graph-canvas").evaluate((el) => {
      const cv = el as HTMLCanvasElement;
      const g = cv.getContext("2d");
      if (!g) return -1;
      const dpr = cv.width / cv.clientWidth;
      const [left, right, top, bottom] = [30, 10, 8, 20].map((v) => v * dpr);
      const pw = cv.width - left - right;
      const ratio = (hz: number) => (Math.log10(hz) - Math.log10(20)) / (Math.log10(20000) - Math.log10(20));
      const x0 = Math.ceil(left + ratio(4400) * pw);
      const data = g.getImageData(x0, top, cv.width - right - x0, cv.height - top - bottom).data;
      let hits = 0;
      for (let i = 0; i < data.length; i += 4) {
        const [r, gr, b] = [data[i], data[i + 1], data[i + 2]];
        if (r > 180 && r - b > 90 && gr > 100) hits++; // the warm --accent-1 curve
      }
      return hits;
    });
    expect(curvePixelsAboveNyquist).toBe(0);
  });

  test("band frequencies stop where the filters do: 45% of the sample rate (48% / 49% for the cuts)", async ({
    app,
  }) => {
    await openStudio(app);
    await addModule(app, "EQ");
    await app.locator(".sfx-eq-module").waitFor();
    // Defaults above the limit show where the filter acts, not the stored value.
    await expect(node(app, "high")).toHaveAttribute("aria-valuenow", "3600");
    await expect(node(app, "lp")).toHaveAttribute("aria-valuemax", "3920");
    // Typed and key edits stop at the limit.
    await bandButton(app, "Mid").click();
    await typeValue(app, "Freq", "6000");
    await expect(node(app, "mid")).toHaveAttribute("aria-valuenow", "3600");
    await node(app, "mid").focus();
    await app.keyboard.press("ArrowRight");
    await expect(node(app, "mid")).toHaveAttribute("aria-valuenow", "3600");
    await app.keyboard.press("ArrowLeft");
    await expect(node(app, "mid")).toHaveAttribute("aria-valuenow", "3398");
  });
});
