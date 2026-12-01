// Level modules in the chain: Soft clip, Gain, Normalize, and the Output fader (P11).
// Spec: docs/testing/keyboard-contract.md
import type { Page } from "@playwright/test";
import {
  addModule,
  downloadButton,
  expect,
  moduleCard,
  openStudio,
  renderSettled,
  setKnob,
  studioShell,
  test,
} from "./fixtures";

const peakDb = async (page: Page): Promise<number> => {
  await renderSettled(page);
  const text = await studioShell(page).getByTitle("Peak amplitude of the output").innerText();
  return Number(/(-?\d+(\.\d+)?) dB/.exec(text)?.[1]);
};

test("P11 Soft clip shaves the peak by its amount; a Normalize after it lifts the result", async ({
  app,
}) => {
  await openStudio(app);
  // The mocked file is a steady sine peaking at -12.2 dBFS.
  await expect.poll(() => peakDb(app)).toBeCloseTo(-12.2, 0);
  await addModule(app, "Soft clip");
  await setKnob(app, "Soft clip", "Peak reduction", "6");
  await setKnob(app, "Soft clip", "Knee", "0"); // hard: the threshold is the new peak
  await expect.poll(() => peakDb(app)).toBeCloseTo(-18.2, 0);

  await addModule(app, "Normalize"); // after the selected Soft clip
  await setKnob(app, "Normalize", "Peak", "-1");
  await expect.poll(() => peakDb(app)).toBeCloseTo(-1.0, 0);

  await downloadButton(app).click();
  const dlg = app.getByRole("dialog", { name: "Download" });
  await expect(dlg).toContainText("Soft clip: peaks 6.0 dB down (hard, 4x oversampled)");
  await expect(dlg).toContainText("Peak normalized to -1.0 dB");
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
  await addModule(app, "Soft clip");
  const os = moduleCard(app, "Soft clip").getByRole("switch", { name: "4x oversampling" });
  await expect(os).toHaveAttribute("aria-checked", "true");
  await setKnob(app, "Soft clip", "Peak reduction", "6");
  await setKnob(app, "Soft clip", "Knee", "0");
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
  for (let i = 0; i < 12; i++) await app.keyboard.press("ArrowUp"); // +6 dB in 0.5 dB steps
  await expect.poll(() => peakDb(app)).toBeCloseTo(-6.2, 0);
  const box = (await fader.boundingBox())!;
  await app.keyboard.down("Control");
  await app.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
  await app.keyboard.up("Control");
  await expect(fader).toHaveValue("0");
  await expect.poll(() => peakDb(app)).toBeCloseTo(-12.2, 0);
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
