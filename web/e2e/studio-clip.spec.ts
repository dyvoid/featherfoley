// Trim & Gain soft clipper and Gain vs. Peak Normalize (P11).
// Spec: docs/testing/keyboard-contract.md
import type { Page } from "@playwright/test";
import { downloadButton, expect, openStudio, studioShell, test } from "./fixtures";

const field = (page: Page, label: string) => studioShell(page).getByLabel(label, { exact: true });
const peakDb = async (page: Page): Promise<number> => {
  const text = await studioShell(page).getByTitle("Peak amplitude of the output").innerText();
  return Number(/(-?\d+(\.\d+)?) dB/.exec(text)?.[1]);
};

test("P11 Soft Clip shaves the peak by its amount, before Peak Normalize", async ({ app }) => {
  await openStudio(app);
  // The mocked file is a steady sine peaking at -12.2 dBFS.
  await expect.poll(() => peakDb(app)).toBeCloseTo(-12.2, 0);
  // Knee and Oversampling can be set before the clipper is on.
  await expect(field(app, "Clip Knee")).toBeEnabled();

  await field(app, "Soft Clip (dB)").fill("6");
  await field(app, "Clip Knee").fill("0"); // hard: the threshold is the new peak
  await expect.poll(() => peakDb(app)).toBeGreaterThan(-18.7);
  await expect.poll(() => peakDb(app)).toBeLessThan(-17.7);

  // Normalizing afterwards lifts the clipped sound to the target.
  await studioShell(app).getByRole("group", { name: "Peak Normalize" }).getByRole("button", { name: "-1.0 dB" }).click();
  await expect.poll(() => peakDb(app)).toBeCloseTo(-1.0, 0);

  await downloadButton(app).click();
  await expect(app.getByRole("dialog", { name: "Download" })).toContainText(
    "Soft clip: peaks 6.0 dB down (hard, 4x oversampled)"
  );
});

test("P11 Output Gain is disabled while Peak Normalize is on, and does not move the level", async ({
  app,
}) => {
  await openStudio(app);
  const gain = field(app, "Output Gain (dB)");
  await gain.fill("6");
  await expect.poll(() => peakDb(app)).toBeCloseTo(-6.2, 0);

  const normalize = studioShell(app).getByRole("group", { name: "Peak Normalize" });
  await normalize.getByRole("button", { name: "-3.0 dB" }).click();
  await expect(gain).toBeDisabled();
  await expect(studioShell(app).getByText("Normalized", { exact: true })).toBeVisible();
  await expect.poll(() => peakDb(app)).toBeCloseTo(-3.0, 0);

  await downloadButton(app).click();
  const dlg = app.getByRole("dialog", { name: "Download" });
  await expect(dlg).toContainText("Peak normalized to -3.0 dB");
  await expect(dlg).not.toContainText("Gain +6.0 dB");
  await app.keyboard.press("Escape");

  await normalize.getByRole("button", { name: "Off" }).click();
  await expect(gain).toBeEnabled();
  await expect.poll(() => peakDb(app)).toBeCloseTo(-6.2, 0);
});

test("P11 Oversampling off is a draft, and the output dialog says so", async ({ app }) => {
  await openStudio(app);
  const os = studioShell(app).getByRole("group", { name: "Oversampling" });
  await expect(os.getByRole("button", { name: "4x" })).toBeEnabled(); // settable while off
  await field(app, "Soft Clip (dB)").fill("6");
  await field(app, "Clip Knee").fill("0");
  await expect(os.getByRole("button", { name: "4x" })).toHaveAttribute("aria-pressed", "true");
  await os.getByRole("button", { name: "Off (draft)" }).click();
  // Same threshold without oversampling: a hard clip sits exactly on it.
  await expect.poll(() => peakDb(app)).toBeCloseTo(-18.2, 0);

  await downloadButton(app).click();
  await expect(app.getByRole("dialog", { name: "Download" })).toContainText(
    "NOT oversampled: draft, may alias"
  );
});
