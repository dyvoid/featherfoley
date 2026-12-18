// Library row waveforms: drawn by the OffscreenCanvas worker, with a main-thread fallback
// that must still draw when the worker is missing or dies after taking a canvas.
import type { Page } from "@playwright/test";
import { expect, row, test } from "./fixtures";

const lit = (page: Page) =>
  page.evaluate(() =>
    Array.from(document.querySelectorAll<HTMLCanvasElement>(".sfx-mini-wave-canvas")).filter(
      (c) => {
        const ctx = c.getContext("2d");
        if (!ctx || c.width === 0) {
          return false;
        }
        const d = ctx.getImageData(0, 0, c.width, c.height).data;
        for (let i = 3; i < d.length; i += 4) {
          if (d[i] > 0) {
            return true;
          }
        }
        return false;
      }
    ).length
  );

test("waveforms draw on the page when OffscreenCanvas is unavailable", async ({ page, api }) => {
  void api;
  await page.addInitScript(() => {
    (HTMLCanvasElement.prototype as unknown as Record<string, unknown>).transferControlToOffscreen =
      undefined;
  });
  await page.goto("/");
  await row(page, 0).waitFor();
  await expect.poll(() => lit(page)).toBeGreaterThan(0);
});

test("waveforms still draw when the worker dies after taking the canvases", async ({
  page,
  api,
}) => {
  void api;
  await page.addInitScript(() => {
    class DeadWorker extends EventTarget {
      onerror: ((e: Event) => void) | null = null;
      constructor() {
        super();
        setTimeout(() => this.onerror?.(new Event("error")), 100);
      }
      postMessage(): void {}
      terminate(): void {}
    }
    (window as unknown as { Worker: unknown }).Worker = DeadWorker;
  });
  await page.goto("/");
  await row(page, 0).waitFor();
  await expect.poll(() => lit(page)).toBeGreaterThan(0);
});
