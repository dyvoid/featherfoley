// Live parameter feedback: what a control draws follows it at once, while the backend render
// waits until the value holds still (src/editor/liveParams.ts). Mocked API: renders are counted.
import type { Page } from "@playwright/test";
import {
  addModule,
  expect,
  moduleCard,
  openStudio,
  renderSettled,
  setKnob,
  studioShell,
  test,
} from "./fixtures";

const clipLevel = async (page: Page): Promise<number> =>
  Number(
    await studioShell(page)
      .locator(".sfx-editor-wave-canvas:visible")
      .getAttribute("data-clip-level")
  );

/** Counts the render requests the page sends from now on. */
function countRenders(page: Page): { count: () => number } {
  let n = 0;
  page.on("request", (r) => {
    if (r.url().includes("/api/fx/render")) {
      n++;
    }
  });
  return { count: () => n };
}

test.describe("Live parameter feedback", () => {
  test.beforeEach(async ({ app }) => {
    await openStudio(app);
    await addModule(app, "Clipper");
    await setKnob(app, "Clipper", "Peak reduction", "3");
    await renderSettled(app);
    await expect.poll(() => clipLevel(app)).toBeGreaterThan(0); // the module view is showing
  });

  test("P16 key nudges move the threshold line at once and render once, after they stop", async ({
    app,
  }) => {
    const renders = countRenders(app);
    const before = await clipLevel(app);
    const dial = moduleCard(app, "Clipper").getByRole("slider", { name: "Peak reduction" });
    await dial.focus();
    for (let i = 0; i < 8; i++) {
      await app.keyboard.press("ArrowUp");
    }
    // Eight steps of 0.5 dB: 4 dB lower, drawn without a render having been sent.
    expect(await clipLevel(app)).toBeCloseTo(before * Math.pow(10, -4 / 20), 3);
    expect(renders.count()).toBe(0);
    // One render of the chain and the module view's two stages, once the value settled.
    await expect.poll(renders.count).toBeGreaterThan(0);
    await renderSettled(app);
    expect(renders.count()).toBeLessThanOrEqual(3);
    // The backend's own threshold has replaced the estimate: the same place.
    expect(await clipLevel(app)).toBeCloseTo(before * Math.pow(10, -4 / 20), 2);
  });

  test("P16 a mouse drag moves the line while dragging and renders only after release", async ({
    app,
  }) => {
    const renders = countRenders(app);
    const before = await clipLevel(app);
    const box = (await moduleCard(app, "Clipper")
      .getByRole("slider", { name: "Peak reduction" })
      .boundingBox())!;
    const x = box.x + box.width / 2;
    const y = box.y + box.height / 2;
    await app.mouse.move(x, y);
    await app.mouse.down();
    await app.mouse.move(x, y - 40, { steps: 20 });
    // The line follows the pointer on the next frame, which a loaded run delays.
    await expect.poll(() => clipLevel(app)).toBeLessThan(before);
    const during = await clipLevel(app);
    expect(renders.count()).toBe(0);
    await app.mouse.up();
    await expect.poll(renders.count).toBeGreaterThan(0);
    await renderSettled(app);
    expect(await clipLevel(app)).toBeCloseTo(during, 2);
  });

  test("P16 structure changes render at once: adding a module does not wait", async ({ app }) => {
    let requestedAt = 0;
    app.on("request", (r) => {
      if (r.url().includes("/api/fx/render") && !requestedAt) {
        requestedAt = Date.now();
      }
    });
    await addModule(app, "Gain");
    const shownAt = Date.now();
    await expect.poll(() => requestedAt).toBeGreaterThan(0);
    // A parameter change would wait out its settle time after the card shows.
    expect(requestedAt - shownAt).toBeLessThan(100);
  });
});
