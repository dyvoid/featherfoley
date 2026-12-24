// Studio layout on short windows (DESIGN.md Readability Rule 4): the rack panel shrinks and its
// cards scroll inside themselves, so nothing overflows and the footer stays on screen.
import type { Page } from "@playwright/test";
import { addModule, moduleCard, moduleRow, openStudio, studioShell, test, expect } from "./fixtures";

// Headless Chromium hides scrollbars, which would hide the room they take: show them here.
test.use({
  launchOptions: {
    ignoreDefaultArgs: ["--hide-scrollbars"],
    ...(process.env.PW_CHROMIUM_PATH ? { executablePath: process.env.PW_CHROMIUM_PATH } : {}),
  },
});

const SIZES: Array<[number, number]> = [
  [1024, 768],
  [1280, 720],
  [1024, 800],
  [1440, 900],
];

test.describe("Studio layout on short windows", () => {
  for (const [w, h] of SIZES) {
    for (const mod of ["Normalize", "EQ"]) {
      test(`${mod} at ${w}x${h}: no overflow, header and footer on screen, rack inside the window`, async ({
        app,
      }) => {
        await app.setViewportSize({ width: w, height: h });
        await openStudio(app);
        await addModule(app, mod);
        const shell = studioShell(app);
        const m = await shell.evaluate((el) => {
          const box = (s: string) => el.querySelector(s)!.getBoundingClientRect();
          return {
            overflow: el.scrollHeight - el.clientHeight,
            headerTop: box(".sfx-editor-header").top,
            shellTop: el.getBoundingClientRect().top,
            rackBottom: box(".sfx-editor-rack").bottom,
            footTop: box(".sfx-statusbar").top,
            footBottom: box(".sfx-statusbar").bottom,
            stage: box(".sfx-editor-stage").height,
          };
        });
        expect(m.overflow).toBe(0);
        expect(m.headerTop).toBeGreaterThanOrEqual(m.shellTop);
        expect(m.rackBottom).toBeLessThanOrEqual(m.footTop + 0.5);
        expect(m.footBottom).toBeLessThanOrEqual(h);
        expect(m.stage).toBeGreaterThanOrEqual(180);
      });
    }
  }
});

// Too short for the waveform's usual minimum and the panel's: the waveform gives way, the panel
// stays above the footer, and nothing under it can scroll the card headers out of view.
test("at 1024x560 the module cards and the Output strip stay inside the panel, headers in view", async ({ app }) => {
  await app.setViewportSize({ width: 1024, height: 560 });
  await openStudio(app);
  await addModule(app, "EQ");
  await addModule(app, "Compressor");
  const m = await studioShell(app).evaluate((el) => {
    const q = (s: string) => el.querySelector<HTMLElement>(s)!;
    const box = (s: string) => q(s).getBoundingClientRect();
    const rack = q(".sfx-editor-rack");
    return {
      rackOverflow: rack.scrollHeight - rack.clientHeight,
      rackBottom: box(".sfx-editor-rack").bottom,
      footTop: box(".sfx-statusbar").top,
      headTop: box(".sfx-module-card-head").top,
      rackTop: box(".sfx-editor-rack").top,
      outputBottom: box(".sfx-output-card").bottom,
    };
  });
  expect(m.rackOverflow).toBe(0);
  expect(m.rackBottom).toBeLessThanOrEqual(m.footTop + 0.5);
  expect(m.headTop).toBeGreaterThanOrEqual(m.rackTop);
  expect(m.outputBottom).toBeLessThanOrEqual(m.footTop);
  // The rest of the Output strip is reached by scrolling it.
  await expect(studioShell(app).getByRole("button", { name: "Output channels" })).toBeInViewport({ ratio: 1 });
  const bottom = await studioShell(app).locator(".sfx-output-card").evaluate((card) => {
    card.scrollTop = card.scrollHeight;
    return card.lastElementChild!.getBoundingClientRect().bottom - card.getBoundingClientRect().bottom;
  });
  expect(bottom).toBeLessThanOrEqual(0.5);
});

// ADR 0019: every card fits the panel at its full height (three rows of knobs at most), so no
// card body scrolls when the window leaves the panel its basis. The chain's scrollbar is always
// there, so this holds whether or not the cards overflow sideways.
test.describe("module cards at the panel's full height", () => {
  // These add every module, one render each: a short sound keeps them quick.
  test.use({ apiOptions: { audioSeconds: 1 } });
  const MODS = ["Gain", "Normalize", "Clipper", "Fades", "Reverse", "Utility", "EQ", "Pitch", "Compressor", "De-esser", "Gate", "Limiter", "Transient shaper", "Saturation", "Bitcrusher", "De-noise", "Ring modulator", "Frequency shifter", "Comb / resonator", "Multiband compressor"];
  const DYNAMICS = ["Compressor", "De-esser", "Gate", "Limiter"];

  const bodyOverflow = (app: Page, mod: string) =>
    moduleCard(app, mod)
      .locator(".sfx-module-card-body")
      .evaluate((el) => el.scrollHeight - el.clientHeight);

  const railScrollbar = (app: Page) =>
    studioShell(app)
      .locator(".sfx-chain-cards")
      .evaluate((el: HTMLElement) => ({ bar: el.offsetHeight - el.clientHeight, overflows: el.scrollWidth > el.clientWidth }));

  test("every module card fits without scrolling, selected or not; one card alone keeps its height", async ({
    app,
  }) => {
    // It adds every module, one render each: it grows with the registry.
    test.slow();
    await app.setViewportSize({ width: 1440, height: 900 });
    await openStudio(app);
    // One card: the rail keeps its scrollbar and the card the height it has with all of them.
    await addModule(app, "Compressor");
    expect(await railScrollbar(app)).toEqual({ bar: 10, overflows: false });
    const alone = (await moduleCard(app, "Compressor").boundingBox())?.height;
    for (const mod of MODS.filter((m) => m !== "Compressor")) await addModule(app, mod);
    expect((await moduleCard(app, "Compressor").boundingBox())?.height).toBe(alone);
    const rack = await studioShell(app).locator(".sfx-editor-rack.sfx-studio-panel").evaluate((el) => {
      const probe = document.createElement("div");
      probe.style.height = "var(--sfx-rack-height)";
      el.appendChild(probe);
      const basis = probe.getBoundingClientRect().height;
      probe.remove();
      return { basis, height: el.getBoundingClientRect().height };
    });
    expect(rack.height).toBeCloseTo(rack.basis, 0);
    expect(await railScrollbar(app)).toEqual({ bar: 10, overflows: true });
    // With Gain selected, each dynamics card shows its hint, not its meter.
    await moduleRow(app, "Gain").getByRole("button", { name: "Gain", exact: true }).click();
    for (const mod of MODS) {
      expect(await bodyOverflow(app, mod), `${mod} card body scrolls`).toBeLessThanOrEqual(0);
    }
    for (const mod of DYNAMICS) {
      await expect(moduleCard(app, mod).getByText("Select this module to measure its input.")).toBeVisible();
      const card = moduleCard(app, mod);
      const before = await card.boundingBox();
      await moduleRow(app, mod).getByRole("button", { name: mod, exact: true }).click();
      await expect(card.getByRole("meter", { name: "Gain reduction" })).toBeVisible();
      expect(await bodyOverflow(app, mod), `${mod} card body scrolls when selected`).toBeLessThanOrEqual(0);
      expect((await card.boundingBox())?.height, `${mod} card changes height`).toBe(before?.height);
    }
  });
});
