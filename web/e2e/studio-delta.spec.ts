// Delta listen: a module's input minus its output instead of the result (P17, key D: S26).
// Spec: docs/testing/keyboard-contract.md
import type { Page } from "@playwright/test";
import {
  addModule,
  expect,
  keydownPrevented,
  libraryTab,
  moduleCard,
  openPage,
  openStudio,
  renderSettled,
  setKnob,
  showTab,
  studioPlayButton,
  studioShell,
  studioTab,
  test,
} from "./fixtures";

interface Started {
  peak: number;
  at: number;
}
interface Probe {
  started: Started[];
  delayedStops: number;
}

// Records what the transport starts (each buffer's peak) and stops scheduled ahead (fade-outs).
async function probeAudio(page: Page): Promise<void> {
  await page.evaluate(() => {
    const probe: Probe = { started: [], delayedStops: 0 };
    (window as unknown as { __audio: Probe }).__audio = probe;
    const start = AudioBufferSourceNode.prototype.start;
    AudioBufferSourceNode.prototype.start = function (
      this: AudioBufferSourceNode,
      ...args: Parameters<AudioBufferSourceNode["start"]>
    ) {
      let peak = 0;
      const b = this.buffer;
      if (b) {
        for (let c = 0; c < b.numberOfChannels; c++) {
          for (const v of b.getChannelData(c)) peak = Math.max(peak, Math.abs(v));
        }
      }
      probe.started.push({ peak, at: this.context.currentTime });
      return start.apply(this, args);
    };
    const stop = AudioBufferSourceNode.prototype.stop;
    AudioBufferSourceNode.prototype.stop = function (this: AudioBufferSourceNode, when?: number) {
      if (when !== undefined && when > this.context.currentTime) probe.delayedStops++;
      return stop.call(this, when);
    };
  });
}

type Interface = { __audio: Probe };
const audio = (page: Page) =>
  page.evaluate(() => (window as unknown as Interface).__audio);
const lastPeak = async (page: Page) => {
  const a = await audio(page);
  return a.started[a.started.length - 1]?.peak ?? -1;
};

const pill = (page: Page) => studioShell(page).locator(".sfx-view-pill");
const deltaToggle = (page: Page) => pill(page).getByRole("button", { name: "Delta", exact: true });
const name = (page: Page) => studioShell(page).locator(".sfx-view-module-name");
const outputBtn = (page: Page) => pill(page).getByRole("button", { name: "Output", exact: true });
const hearing = (page: Page) => studioShell(page).locator(".sfx-delta-pill");
const wave = (page: Page) => studioShell(page).locator(".sfx-editor-wave-canvas:visible");
const rowName = (page: Page, label: string) =>
  studioShell(page).locator(".sfx-chain-row-name", { hasText: new RegExp(`^${label}$`) });

test.describe("Studio delta", () => {
  test.beforeEach(async ({ app }) => {
    await probeAudio(app);
    await openStudio(app);
  });

  test("P17 the switch keeps its buttons; Delta is disabled where it does not apply", async ({ app }) => {
    const buttons = () =>
      pill(app)
        .getByRole("button")
        .evaluateAll((bs) => bs.map((b) => [b.textContent?.trim(), (b as HTMLButtonElement).disabled]));
    // No module: Output and Delta disabled, Final output on.
    expect(await buttons()).toEqual([
      ["Output", true],
      ["Delta", true],
      ["Final output", false],
    ]);
    await expect(pill(app).getByRole("button", { name: "Final output" })).toHaveAttribute("aria-pressed", "true");
    await addModule(app, "Gain");
    await expect(name(app)).toHaveText("Gain");
    expect(await buttons()).toEqual([
      ["Output", false],
      ["Delta", true],
      ["Final output", false],
    ]);
    await app.locator("body").click({ position: { x: 2, y: 2 } });
    expect(await keydownPrevented(app, { key: "d", code: "KeyD" })).toBe(false);
    await addModule(app, "Clipper");
    await expect(deltaToggle(app)).toBeEnabled();
    await expect(deltaToggle(app)).toHaveAttribute("title", /input minus its output/);
    // The buttons stay where they are whatever the module's name.
    const box = await deltaToggle(app).boundingBox();
    await addModule(app, "Compressor");
    expect((await deltaToggle(app).boundingBox())?.x).toBeCloseTo(box?.x ?? 0, 0);
    for (const label of ["EQ", "Gate", "De-esser", "Limiter"]) {
      await addModule(app, label);
      await expect(deltaToggle(app)).toBeEnabled();
    }
  });

  test("P17 mouse only: Delta plays and draws the module's delta; the pill's × goes back", async ({
    app,
  }) => {
    await addModule(app, "Clipper");
    await setKnob(app, "Clipper", "Peak reduction", "2");
    // The render waits until the knob holds still (P16), then settles.
    await app.waitForTimeout(400);
    await renderSettled(app);
    await studioPlayButton(app).click();
    await expect(studioPlayButton(app)).toHaveClass(/playing/);
    const resultPeak = await lastPeak(app);
    expect(resultPeak).toBeGreaterThan(0.05);

    await deltaToggle(app).click();
    await expect(deltaToggle(app)).toHaveAttribute("aria-pressed", "true");
    await expect(hearing(app)).toContainText("Hearing delta: Clipper");
    // What plays now is the delta: the peaks the clip removed, well below the result.
    await expect.poll(() => lastPeak(app)).toBeLessThan(resultPeak * 0.5);
    expect(await lastPeak(app)).toBeGreaterThan(0.005);
    // The switch crossfades: the result fades out instead of stopping at once.
    expect((await audio(app)).delayedStops).toBeGreaterThan(0);
    // The waveform draws the delta with the input behind it, without the clip lines.
    await expect(wave(app)).toHaveAttribute("data-ghost", "true");
    await expect(wave(app)).not.toHaveAttribute("data-clip-level", /.+/);
    await expect(studioPlayButton(app)).toHaveClass(/playing/);

    await hearing(app).getByRole("button", { name: "Stop hearing the delta" }).click();
    await expect(hearing(app)).toHaveCount(0);
    await expect(deltaToggle(app)).toHaveAttribute("aria-pressed", "false");
    await expect.poll(() => lastPeak(app)).toBeCloseTo(resultPeak, 3);
    await expect(wave(app)).toHaveAttribute("data-clip-level", /.+/);
  });

  test("S26 keyboard only: D turns Delta on and off, from a focused control too; repeat does nothing", async ({
    app,
  }) => {
    await addModule(app, "Clipper");
    await app.locator("body").click({ position: { x: 2, y: 2 } });
    await app.keyboard.press("d");
    await expect(hearing(app)).toBeVisible();
    await expect(deltaToggle(app)).toHaveAttribute("aria-pressed", "true");
    expect(await keydownPrevented(app, { key: "d", code: "KeyD", repeat: true })).toBe(false);
    await expect(hearing(app)).toBeVisible();
    // From a focused knob.
    await moduleCard(app, "Clipper").getByRole("slider").first().focus();
    await app.keyboard.press("d");
    await expect(hearing(app)).toHaveCount(0);
    // Typing into a text field is never a shortcut (S10).
    await moduleCard(app, "Clipper")
      .getByRole("button", { name: "Peak reduction value, type to set" })
      .click();
    await app.keyboard.press("d");
    await expect(hearing(app)).toHaveCount(0);
    await app.keyboard.press("Escape");
  });

  test("P17 the pick is kept: Delta falls back on a module without one and comes back", async ({
    app,
  }) => {
    await addModule(app, "EQ");
    await addModule(app, "Gain");
    await addModule(app, "Clipper");
    await deltaToggle(app).click();
    await expect(hearing(app)).toContainText("Hearing delta: Clipper");
    // Follows to the EQ.
    await rowName(app, "EQ").click();
    await expect(hearing(app)).toContainText("Hearing delta: EQ");
    // Gain has none: Output shows, nothing plays the delta.
    await rowName(app, "Gain").click();
    await expect(hearing(app)).toHaveCount(0);
    await expect(outputBtn(app)).toHaveAttribute("aria-pressed", "true");
    await expect(deltaToggle(app)).toBeDisabled();
    // Back on the Clipper: Delta again.
    await rowName(app, "Clipper").click();
    await expect(deltaToggle(app)).toHaveAttribute("aria-pressed", "true");
    await expect(hearing(app)).toContainText("Hearing delta: Clipper");
    // Escape in the list selects Output: Final output shows; back on a module, Delta again.
    await rowName(app, "Clipper").focus();
    await app.keyboard.press("Escape");
    await expect(hearing(app)).toHaveCount(0);
    await expect(pill(app).getByRole("button", { name: "Final output" })).toHaveAttribute("aria-pressed", "true");
    await rowName(app, "EQ").click();
    await expect(hearing(app)).toContainText("Hearing delta: EQ");
  });

  test("P17 the delta leaves out the module's own gain and follows its Mix", async ({ app }) => {
    // The mocked Limiter is its drive alone: a louder result, nothing removed.
    await addModule(app, "Limiter");
    await setKnob(app, "Limiter", "Drive", "12");
    await app.waitForTimeout(400);
    await renderSettled(app);
    await studioPlayButton(app).click();
    await expect.poll(() => lastPeak(app)).toBeGreaterThan(0.5);
    await deltaToggle(app).click();
    await expect(hearing(app)).toContainText("Hearing delta: Limiter");
    await expect.poll(() => lastPeak(app)).toBeLessThan(1e-4);
    await setKnob(app, "Limiter", "Mix", "50");
    await app.waitForTimeout(400);
    await renderSettled(app);
    await expect.poll(() => lastPeak(app)).toBeLessThan(1e-4);

    // A Clipper's delta halves at Mix 50 and is silent at Mix 0.
    await addModule(app, "Clipper");
    await setKnob(app, "Clipper", "Peak reduction", "6");
    await app.waitForTimeout(400);
    await renderSettled(app);
    await expect(hearing(app)).toContainText("Hearing delta: Clipper");
    await expect.poll(() => lastPeak(app)).toBeGreaterThan(0.01);
    const full = await lastPeak(app);
    await setKnob(app, "Clipper", "Mix", "50");
    await app.waitForTimeout(400);
    await renderSettled(app);
    await expect.poll(() => lastPeak(app)).toBeCloseTo(full / 2, 3);
    await setKnob(app, "Clipper", "Mix", "0");
    await app.waitForTimeout(400);
    await renderSettled(app);
    await expect.poll(() => lastPeak(app)).toBeLessThan(1e-6);
  });

  test("P17 Output, Delta and Final output are one choice", async ({ app }) => {
    await addModule(app, "Clipper");
    const final = pill(app).getByRole("button", { name: "Final output" });
    await final.click();
    await expect(name(app)).not.toHaveClass(/active/);
    await deltaToggle(app).click();
    await expect(final).toHaveAttribute("aria-pressed", "false");
    await expect(hearing(app)).toBeVisible();
    await final.click();
    await expect(hearing(app)).toHaveCount(0);
    await expect(deltaToggle(app)).toHaveAttribute("aria-pressed", "false");
    await outputBtn(app).click();
    await expect(outputBtn(app)).toHaveAttribute("aria-pressed", "true");
    await expect(final).toHaveAttribute("aria-pressed", "false");
    // From Final output, D picks Delta.
    await final.click();
    await app.locator("body").click({ position: { x: 2, y: 2 } });
    await app.keyboard.press("d");
    await expect(hearing(app)).toBeVisible();
  });

  test("P17 opening Loop, Variations or Split turns Delta off", async ({ app }) => {
    await addModule(app, "Clipper");
    for (const p of ["loop", "variations", "split"] as const) {
      await rowName(app, "Clipper").click();
      await deltaToggle(app).click();
      await expect(hearing(app)).toBeVisible();
      await openPage(app, p);
      await app.keyboard.press("Escape");
      await showTab(app, "Edit");
      await expect(deltaToggle(app)).toHaveAttribute("aria-pressed", "false");
      await expect(outputBtn(app)).toHaveAttribute("aria-pressed", "true");
      await expect(hearing(app)).toHaveCount(0);
    }
  });

  test("P17 Delta is monitoring only: undo leaves it alone", async ({ app }) => {
    await addModule(app, "Clipper");
    await setKnob(app, "Clipper", "Peak reduction", "6");
    await deltaToggle(app).click();
    await expect(hearing(app)).toBeVisible();
    // Undo has nothing of it: Ctrl+Z undoes the knob, Delta stays as it is.
    await app.locator("body").click({ position: { x: 2, y: 2 } });
    await app.keyboard.press("Control+z");
    await expect(hearing(app)).toBeVisible();
  });

  test("P17 a new file starts with Delta off; the Library and back keeps it", async ({ app }) => {
    await addModule(app, "Clipper");
    await deltaToggle(app).click();
    await libraryTab(app).click();
    await studioTab(app).click();
    await expect(hearing(app)).toContainText("Hearing delta: Clipper");
    await libraryTab(app).click();
    await app.keyboard.press("ArrowDown");
    await openStudio(app);
    await expect(rowName(app, "Clipper")).toHaveCount(0);
    await expect(hearing(app)).toHaveCount(0);
  });
});
