// Studio layout on short windows (DESIGN.md Readability Rule 4): the rack panel shrinks and its
// cards scroll inside themselves, so nothing overflows and the footer stays on screen.
import { addModule, openStudio, studioShell, test, expect } from "./fixtures";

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
