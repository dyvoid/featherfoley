// Studio layout on short windows (DESIGN.md Readability Rule 4): the rack panel shrinks and its
// cards scroll inside themselves, so nothing overflows and the footer stays on screen.
import { addModule, moduleCard, openStudio, studioShell, test, expect } from "./fixtures";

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

// ADR 0019: every card fits the panel at its full height (three rows of knobs at most), so no
// card body scrolls when the window leaves the panel its basis.
test("every module card fits the panel at full height without scrolling", async ({ app }) => {
  await app.setViewportSize({ width: 1440, height: 900 });
  await openStudio(app);
  const mods = ["Gain", "Normalize", "Clipper", "Fades", "Reverse", "Utility", "EQ", "Pitch", "Compressor"];
  for (const mod of mods) await addModule(app, mod);
  const rack = await studioShell(app).locator(".sfx-editor-rack.sfx-studio-panel").evaluate((el) => {
    const basis = parseFloat(getComputedStyle(el).getPropertyValue("--sfx-rack-height"));
    return { basis, height: el.getBoundingClientRect().height };
  });
  expect(rack.height).toBeCloseTo(rack.basis, 0);
  for (const mod of mods) {
    const overflow = await moduleCard(app, mod)
      .locator(".sfx-module-card-body")
      .evaluate((el) => el.scrollHeight - el.clientHeight);
    expect(overflow, `${mod} card body scrolls`).toBeLessThanOrEqual(0);
  }
});
