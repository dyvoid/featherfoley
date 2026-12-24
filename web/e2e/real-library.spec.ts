// A library as real collections name it (fixtures.ts `realLibrary`): names past 100 characters,
// folders nested eight deep, accented, CJK, Hebrew, emoji and URL-special characters, seen in a
// wide and a narrow window. Nothing may leave the window or cover another control, a clipped
// name keeps its full text in a tooltip, and the names reach the screen as written.
import type { Page } from "@playwright/test";
import {
  addModule,
  backToEdit,
  openPage,
  openStudio,
  row,
  setTrimStart,
  studioShell,
  test,
  expect,
  usesSplitBackend,
} from "./fixtures";

usesSplitBackend();

test.use({ apiOptions: { realLibrary: true } });

/** Visible elements whose box ends past the window's right edge (tooltip bubbles excepted). */
async function offscreen(page: Page): Promise<string[]> {
  // A drawer sliding out is off screen on purpose: measure once transitions have finished.
  await page.waitForFunction(() =>
    document.getAnimations().every((a) => a.playState !== "running" || a.effect?.getTiming().iterations === Infinity)
  );
  return page.evaluate(() => {
    const out: string[] = [];
    for (const el of Array.from(document.querySelectorAll<HTMLElement>("body *"))) {
      if (el.closest(".ds-helptip-bubble")) continue;
      const cs = getComputedStyle(el);
      if (cs.display === "none" || cs.visibility === "hidden") continue;
      const b = el.getBoundingClientRect();
      if (b.width > 0 && b.right > window.innerWidth + 1) out.push(`${el.tagName}.${el.className}`);
    }
    return out;
  });
}

/** Whether two elements' boxes overlap. */
async function overlap(page: Page, a: string, b: string): Promise<boolean> {
  return page.evaluate(
    ([sa, sb]) => {
      const ea = document.querySelector(sa);
      const eb = document.querySelector(sb);
      if (!ea || !eb) throw new Error(`overlap: ${!ea ? sa : sb} not found`);
      const x = ea.getBoundingClientRect();
      const y = eb.getBoundingClientRect();
      return x.left < y.right && y.left < x.right && x.top < y.bottom && y.top < x.bottom;
    },
    [a, b]
  );
}

for (const width of [1400, 760, 600]) {
  test(`at ${width}px nothing leaves the window, in the library or any Studio page`, async ({ app }) => {
    await app.setViewportSize({ width, height: 760 });
    await app.keyboard.press("ArrowDown");
    expect(await offscreen(app)).toEqual([]);
    await openStudio(app);
    expect(await offscreen(app)).toEqual([]);
    // The marker readouts and the view controls share the waveform's bar: neither covers the other.
    const shell = ".sfx-editor-shell:not([hidden]) .sfx-studio-base";
    expect(
      await overlap(app, `${shell} .sfx-editor-stage-hud-left`, `${shell} .sfx-editor-stage-hud-right`)
    ).toBe(false);
    for (const p of ["loop", "variations", "split"] as const) {
      await openPage(app, p);
      expect(await offscreen(app), p).toEqual([]);
    }
    await backToEdit(app);
  });
}

test("the Split page's piece buttons are not covered by the transport in a narrow window", async ({ app }) => {
  await app.setViewportSize({ width: 600, height: 760 });
  await openStudio(app);
  await openPage(app, "split");
  const sheet = ".sfx-studio-sheet";
  expect(await overlap(app, `${sheet} .sfx-editor-transport-left .ds-btn`, `${sheet} .sfx-tp-pill`)).toBe(false);
});

test("a clipped name or path keeps its full text in a tooltip", async ({ app }) => {
  await row(app, 0).click();
  await expect(row(app, 0).locator(".sfx-row-filename")).toHaveAttribute("title", /^METAL_IMPACT_.*_FINAL_MASTER\.wav$/);
  const inspector = app.locator(".sfx-inspector");
  await expect(inspector.locator(".sfx-inspector-filename")).toHaveAttribute("title", /_FINAL_MASTER\.wav$/);
  await expect(inspector.locator(".sfx-inspector-filepath")).toHaveAttribute(
    "title",
    /^D:\/Sound Effects Libraries .*\/96k 24bit\/METAL_IMPACT_/
  );
  // A deep folder is clipped at its start: the folder the file is in stays in view.
  const path = inspector.locator(".sfx-inspector-filepath");
  const shown = await path.evaluate((el) => {
    const r = document.createRange();
    r.selectNodeContents(el);
    const box = el.getBoundingClientRect();
    const text = r.getBoundingClientRect();
    return { clipped: text.width > box.width, endVisible: text.right <= box.right + 1 };
  });
  expect(shown).toEqual({ clipped: true, endVisible: true });
});

test("non-Latin names reach the screen as written, in the list and in the Split piece names", async ({ app }) => {
  await expect(row(app, 1)).toContainText("渋谷スクランブル交差点");
  await expect(row(app, 3)).toContainText("עיר_העתיקה");
  await expect(row(app, 4)).toContainText("🔔");
  await row(app, 1).click();
  await openStudio(app);
  await openPage(app, "split");
  // The first Split answer starts the planner process, which can take a while.
  await expect(studioShell(app).locator(".sfx-hud-pill-name")).toHaveAttribute("title", /渋谷スクランブル交差点/, {
    timeout: 20_000,
  });
});

test("a folder nested eight deep still shows its name in the folder pane", async ({ app }) => {
  for (let i = 0; i < 12; i++) {
    const closed = app.locator(".sfx-ft-tree").getByRole("button", { name: "Expand folder" });
    if ((await closed.count()) === 0) break;
    await closed.first().click();
  }
  const deepest = app.locator(".sfx-ft-label", { hasText: "96k 24bit" });
  await expect(deepest).toBeVisible();
  const width = await deepest.evaluate((el) => el.getBoundingClientRect().width);
  expect(width).toBeGreaterThanOrEqual(40);
});

test("the Studio's output buttons stay on the file's row at 1024px", async ({ app }) => {
  await app.setViewportSize({ width: 1024, height: 768 });
  await openStudio(app);
  const header = studioShell(app).locator(".sfx-editor-header").first();
  const openTop = await header.getByRole("button", { name: "Open file" }).evaluate((e) => e.getBoundingClientRect().top);
  const dlTop = await header.getByRole("button", { name: "Download", exact: true }).evaluate((e) => e.getBoundingClientRect().top);
  expect(Math.abs(openTop - dlTop)).toBeLessThan(4);
});

test.describe("a long file with a search match", () => {
  // Long enough for the Studio to offer "Trim to match": the bar's fullest state.
  test.use({
    apiOptions: { realLibrary: true, audioSeconds: 30, hit: { duration_s: 30, best_offset_s: 10, best_end_s: 20 } },
  });
  for (const width of [1280, 1400]) {
    test(`at ${width}px a trimmed sound's waveform bar stays one row`, async ({ app }) => {
      await app.setViewportSize({ width, height: 800 });
      await openStudio(app);
      await addModule(app, "Gain");
      await setTrimStart(app, 200);
      const bar = studioShell(app).locator(".sfx-studio-base .sfx-editor-stage-bar");
      await expect(bar.getByRole("button", { name: "Full length" })).toBeVisible();
      await expect(bar.getByRole("button", { name: "Trim to match" })).toBeVisible();
      const tops = await bar.evaluate((el) =>
        [".sfx-editor-stage-hud-left", ".sfx-editor-stage-hud-right"].map(
          (s) => Math.round(el.querySelector(s)!.getBoundingClientRect().top)
        )
      );
      expect(Math.abs(tops[0] - tops[1])).toBeLessThan(8);
    });
  }
});

test("a short file name takes only its own width in the Studio header", async ({ app }) => {
  await row(app, 5).click(); // a.wav
  await openStudio(app);
  const meta = studioShell(app).locator(".sfx-editor-toolbar-main .sfx-editor-file-meta");
  const width = await meta.evaluate((el) => el.getBoundingClientRect().width);
  expect(width).toBeLessThan(200);
});
