// Level modules in the chain: Clipper, Gain, Normalize, and the Output fader (P11).
// Spec: docs/testing/keyboard-contract.md
import type { Page } from "@playwright/test";
import {
  addModule,
  downloadButton,
  expect,
  moduleCard,
  moduleRow,
  openStudio,
  renderSettled,
  setKnob,
  studioPlayButton,
  studioShell,
  test,
} from "./fixtures";

const peakDb = async (page: Page): Promise<number> => {
  await renderSettled(page);
  const text = await studioShell(page).getByTitle("Peak amplitude of the output").innerText();
  return Number(/(-?\d+(\.\d+)?) dB/.exec(text)?.[1]);
};

test("P11 The Clipper shaves the peak by its amount; a Normalize after it lifts the result", async ({
  app,
}) => {
  await openStudio(app);
  // The mocked file is a steady sine peaking at -12.2 dBFS.
  await expect.poll(() => peakDb(app)).toBeCloseTo(-12.2, 0);
  await addModule(app, "Clipper");
  await setKnob(app, "Clipper", "Peak reduction", "6");
  await setKnob(app, "Clipper", "Knee", "0"); // hard: the threshold is the new peak
  await expect.poll(() => peakDb(app)).toBeCloseTo(-18.2, 0);

  await addModule(app, "Normalize"); // after the selected Clipper
  await setKnob(app, "Normalize", "Peak", "-1");
  await expect.poll(() => peakDb(app)).toBeCloseTo(-1.0, 0);

  await downloadButton(app).click();
  const dlg = app.getByRole("dialog", { name: "Download" });
  await expect(dlg).toContainText("Clipper: peaks 6.0 dB down (hard, 4x oversampled)");
  await expect(dlg).toContainText("Peak normalized to -1.0 dB");
});

test("P13 the Clipper card: the curve follows the knobs at once, the level and reduction come with the render", async ({
  app,
}) => {
  await openStudio(app);
  await addModule(app, "Clipper");
  const card = moduleCard(app, "Clipper");
  const meter = card.getByRole("meter", { name: "Gain reduction" });
  const dot = card.locator(".sfx-dyn-curve .sfx-graph-level-dot");
  // Stopped: the loudest moment, at the peak, and the most taken off anywhere.
  await expect(meter).toHaveAttribute("aria-valuetext", /dB at most$/);
  await expect(dot).toBeVisible();
  await expect(dot).not.toHaveClass(/now/);
  // Hold every render: the curve and the dot on it must not wait for one, the reduction does.
  let release = () => {};
  const held = new Promise<void>((resolve) => (release = resolve));
  await app.route("**/api/fx/render**", async (route) => {
    await held;
    await route.fallback();
  });
  const curve = card.locator(".sfx-dyn-curve polyline");
  const curveBefore = await curve.getAttribute("points");
  const dotBefore = await dot.getAttribute("cy");
  const meterBefore = await meter.getAttribute("aria-valuetext");
  await setKnob(app, "Clipper", "Knee", "0");
  await setKnob(app, "Clipper", "Peak reduction", "6");
  await expect(curve).not.toHaveAttribute("points", curveBefore ?? "");
  await expect(dot).not.toHaveAttribute("cy", dotBefore ?? "");
  await expect(meter).toHaveAttribute("aria-valuetext", meterBefore ?? "");
  release();
  // A hard clip 6 dB under the peak takes 6 dB off it.
  await expect.poll(async () => Number(await meter.getAttribute("aria-valuenow"))).toBeCloseTo(6, 0);

  // Playing: the playhead's moment, filled.
  await app.keyboard.press("Space");
  await expect(studioPlayButton(app)).toHaveClass(/playing/);
  await expect(dot).toHaveClass(/now/);
  await expect(meter).toHaveAttribute("aria-valuetext", /dB now$/);
  await app.keyboard.press("Space");
  await expect(studioPlayButton(app)).not.toHaveClass(/playing/);
  await expect(meter).toHaveAttribute("aria-valuetext", /dB at most$/);
  await expect(dot).not.toHaveClass(/now/);

  await setKnob(app, "Clipper", "Peak reduction", "0");
  await expect(meter).toHaveAttribute("aria-valuetext", "0.0 dB at most");
});

test("P13 behind another module and not selected, the Clipper card does not guess its input", async ({
  app,
}) => {
  await openStudio(app);
  await addModule(app, "Gain");
  await addModule(app, "Clipper");
  const card = moduleCard(app, "Clipper");
  const meter = card.getByRole("meter", { name: "Gain reduction" });
  await expect(meter).toHaveAttribute("aria-valuetext", /dB at most$/);
  const box = await card.boundingBox();
  await moduleRow(app, "Gain").getByRole("button", { name: "Gain", exact: true }).click();
  await expect(card.getByText("Select this module to measure its input.")).toBeVisible();
  await expect(meter).toHaveCount(0);
  await expect(card.locator(".sfx-graph-level-dot")).toHaveCount(0);
  expect(await card.boundingBox()).toEqual(box);
  await moduleRow(app, "Clipper").getByRole("button", { name: "Clipper", exact: true }).click();
  await expect(meter).toHaveAttribute("aria-valuetext", /dB at most$/);
});

test("P11 Gain and Normalize are separate modules: their order decides the level", async ({
  app,
}) => {
  await openStudio(app);
  await addModule(app, "Gain");
  await setKnob(app, "Gain", "Gain", "6");
  await expect.poll(() => peakDb(app)).toBeCloseTo(-6.2, 0);
  await addModule(app, "Normalize"); // after Gain: it sets the level
  await setKnob(app, "Normalize", "Peak", "-3");
  await expect.poll(() => peakDb(app)).toBeCloseTo(-3.0, 0);
  // Gain after Normalize instead moves the normalized level.
  const gainName = studioShell(app).locator(".sfx-chain-row-name", { hasText: /^Gain$/ });
  await gainName.focus();
  await app.keyboard.press("Alt+ArrowDown");
  await expect.poll(() => peakDb(app)).toBeCloseTo(3.0, 0);

  await downloadButton(app).click();
  const dlg = app.getByRole("dialog", { name: "Download" });
  await expect(dlg).toContainText("Peak normalized to -3.0 dB");
  await expect(dlg).toContainText("Gain +6.0 dB");
});

test("P11 Oversampling off is a draft, and the output dialog says so", async ({ app }) => {
  await openStudio(app);
  await addModule(app, "Clipper");
  const os = moduleCard(app, "Clipper").getByRole("switch", { name: "4x oversampling" });
  await expect(os).toHaveAttribute("aria-checked", "true");
  await setKnob(app, "Clipper", "Peak reduction", "6");
  await setKnob(app, "Clipper", "Knee", "0");
  await os.click();
  await expect(os).toHaveAttribute("aria-checked", "false");
  // Same threshold without oversampling: a hard clip sits exactly on it.
  await expect.poll(() => peakDb(app)).toBeCloseTo(-18.2, 0);

  await downloadButton(app).click();
  await expect(app.getByRole("dialog", { name: "Download" })).toContainText(
    "NOT oversampled: draft, may alias"
  );
});

test("P12 the Output fader sets the level after every module; Ctrl+click resets it", async ({
  app,
}) => {
  await openStudio(app);
  const fader = studioShell(app).getByLabel("Output gain (dB)");
  await fader.focus();
  await app.keyboard.press("End"); // the master range tops out at +6 dB
  await expect(fader).toHaveAttribute("aria-valuetext", "+6.0 dB");
  await expect.poll(() => peakDb(app)).toBeCloseTo(-6.2, 0);
  const box = (await fader.boundingBox())!;
  await app.keyboard.down("Control");
  await app.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
  await app.keyboard.up("Control");
  await expect(fader).toHaveAttribute("aria-valuetext", "0.0 dB");
  await expect.poll(() => peakDb(app)).toBeCloseTo(-12.2, 0);
  await fader.focus();
  await app.keyboard.press("Home"); // the bottom is -inf: silence
  await expect(fader).toHaveAttribute("aria-valuetext", "-∞ dB");
  await expect.poll(() => peakDb(app)).toBeLessThan(-80);
});

test("P12 a knob resets with Ctrl+click and double-click", async ({ app }) => {
  await openStudio(app);
  await addModule(app, "Gain");
  const knob = moduleCard(app, "Gain").getByRole("slider", { name: "Gain" });
  await setKnob(app, "Gain", "Gain", "6");
  await expect(knob).toHaveAttribute("aria-valuenow", "6");
  await knob.click({ modifiers: ["Control"] });
  await expect(knob).toHaveAttribute("aria-valuenow", "0");
  await setKnob(app, "Gain", "Gain", "-3");
  await knob.dblclick();
  await expect(knob).toHaveAttribute("aria-valuenow", "0");
});
