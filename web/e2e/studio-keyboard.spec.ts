// Studio keyboard contract, rules S1-S12.
// Spec: docs/testing/keyboard-contract.md
import type { Locator, Page } from "@playwright/test";
import {
  addModule,
  downloadButton,
  downloadDialog,
  expect,
  holdKey,
  keydownPrevented,
  makeWav,
  moduleCard,
  openPage,
  openStudio,
  openStudioEdited,
  row,
  saveCalls,
  saveDialog,
  showTab,
  statusbar,
  studioFront,
  studioPlayButton,
  studioShell,
  test,
  usesSplitBackend,
} from "./fixtures";

usesSplitBackend();

const tab = (page: Page, name: string) => page.getByRole("tab", { name, exact: true });
// The trim markers' IN / OUT fields (S21); the mocked file is 10 s long.
const trimStart = (page: Page) => page.getByLabel("Trim start", { exact: true });
const trimEnd = (page: Page) => page.getByLabel("Trim end", { exact: true });
/** The IN field's text for a start trim of `ms`. */
const atMs = (ms: number) => `${(ms / 1000).toFixed(3)}s`;
/** The OUT field's text for `ms` trimmed off the 10 s file's end. */
const outMs = (ms: number) => atMs(10_000 - ms);
/** A Gain module's knob value field: a text field inside the Studio. */
async function gainValueField(page: Page): Promise<Locator> {
  await addModule(page, "Gain");
  await moduleCard(page, "Gain").getByRole("button", { name: "Gain value, type to set" }).click();
  return moduleCard(page, "Gain").getByRole("textbox", { name: "Gain value" });
}
const timeNow = (page: Page) => studioFront(page).locator(".sfx-tp-time span").first();
/** The audio clock starts when the OS opens its output stream, which takes seconds when a full run loads the machine. */
const AUDIO_CLOCK_START_MS = 40_000;
const snapCheckbox = (page: Page) => page.getByRole("checkbox", { name: /Snap markers/ });
const outputGain = (page: Page) => page.getByLabel("Output gain (dB)", { exact: true });

/** Drag a WAV over the library and drop it on the named drop target. */
async function dropFile(page: Page, target: string, name: string): Promise<void> {
  const dt = await page.evaluateHandle(
    ([b64, fileName]) => {
      const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
      const data = new DataTransfer();
      data.items.add(new File([bytes], fileName, { type: "audio/wav" }));
      return data;
    },
    [makeWav(1).toString("base64"), name] as const
  );
  await page.locator(".sfx-shell").dispatchEvent("dragover", { dataTransfer: dt });
  const zone = page.locator(".sfx-drop-zone", { hasText: target });
  await zone.dispatchEvent("dragover", { dataTransfer: dt });
  await zone.dispatchEvent("drop", { dataTransfer: dt });
}

/** Count loop searches sent to the backend from now on (one per run of the loop finder). */
async function countLoopSearches(page: Page): Promise<void> {
  await page.evaluate(() => {
    const w = window as unknown as { __loopSearches: number; fetch: typeof fetch };
    w.__loopSearches = 0;
    const orig = w.fetch.bind(window);
    w.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input instanceof Request ? input.url : input).includes("/api/fx/loop-candidates")) {
        w.__loopSearches += 1;
      }
      return orig(input, init);
    };
  });
}
const loopSearchCount = (page: Page) =>
  page.evaluate(() => (window as unknown as { __loopSearches: number }).__loopSearches);

test.describe("Studio, nothing focused", () => {
  test.beforeEach(async ({ app }) => {
    await openStudio(app);
  });

  test("S1 Space plays and pauses", async ({ app }) => {
    await expect(studioPlayButton(app)).not.toHaveClass(/playing/);
    await app.keyboard.press("Space");
    await expect(studioPlayButton(app)).toHaveClass(/playing/);
    await app.keyboard.press("Space");
    await expect(studioPlayButton(app)).not.toHaveClass(/playing/);
  });

  test("S1 holding Space does not toggle playback repeatedly", async ({ app }) => {
    await holdKey(app, "Space", 6);
    await expect(studioPlayButton(app)).toHaveClass(/playing/);
  });

  test.describe("short clip", () => {
    test.use({ apiOptions: { audioSeconds: 1 } });

    test("S1 Space after playing through starts again from the top", async ({ app }) => {
      await app.keyboard.press("Space");
      await expect(studioPlayButton(app)).not.toHaveClass(/playing/, { timeout: 3000 });
      await expect(timeNow(app)).toHaveText("0:00.00");
      await app.keyboard.press("Space");
      await expect(studioPlayButton(app)).toHaveClass(/playing/);
      await expect(timeNow(app)).not.toHaveText("0:01.00");
    });
  });

  test("S2 number keys do nothing in the Studio; a page opens over the tab in front", async ({
    app,
  }) => {
    for (const code of ["Digit1", "Digit2", "Digit3", "Digit4", "Digit5"]) {
      expect(await keydownPrevented(app, { code, key: code.slice(-1) })).toBe(false);
    }
    await expect(tab(app, "Edit")).toHaveAttribute("aria-selected", "true");
    await expect(studioShell(app)).toHaveAttribute("data-page", "edit");
    await app.keyboard.press("c");
    await expect(tab(app, "Create")).toHaveAttribute("aria-selected", "true");
    await openPage(app, "variations");
    await expect(studioShell(app)).toHaveAttribute("data-page", "variations");
    await app.keyboard.press("Escape");
    await expect(tab(app, "Create"), "Back shows the tab it opened over").toHaveAttribute(
      "aria-selected",
      "true"
    );
    await showTab(app, "Edit");
    await expect(tab(app, "Edit")).toHaveAttribute("aria-selected", "true");
    await showTab(app, "Create");
    await expect(tab(app, "Create")).toHaveAttribute("aria-selected", "true");
  });

  test("S20 C switches between the Edit and Create tabs; from a page it closes it first", async ({
    app,
  }) => {
    const create = studioShell(app).getByRole("button", { name: "Create loop" });
    await expect(tab(app, "Edit")).toHaveAttribute("aria-selected", "true");
    await expect(create).toHaveCount(0);
    expect(await keydownPrevented(app, { code: "KeyC", key: "c" })).toBe(true);
    await expect(tab(app, "Create")).toHaveAttribute("aria-selected", "true");
    await expect(create).toBeVisible();
    await app.keyboard.press("c");
    await expect(tab(app, "Edit")).toHaveAttribute("aria-selected", "true");

    await openPage(app, "split");
    await expect(studioShell(app)).toHaveAttribute("data-page", "split");
    await app.keyboard.press("c");
    await expect(studioShell(app)).toHaveAttribute("data-page", "edit");
    // The page opened over the Create tab; C closes it and switches to Edit.
    await expect(tab(app, "Edit")).toHaveAttribute("aria-selected", "true");

    // A click on the tab does the same; held C does not keep switching.
    await tab(app, "Edit").click();
    await expect(tab(app, "Edit")).toHaveAttribute("aria-selected", "true");
    await holdKey(app, "KeyC", 4);
    await expect(tab(app, "Create")).toHaveAttribute("aria-selected", "true");
  });

  test("P6 the Create tab's buttons open the pages", async ({ app }) => {
    await tab(app, "Create").click();
    await studioShell(app).getByRole("button", { name: "Create variations" }).click();
    await expect(studioShell(app)).toHaveAttribute("data-page", "variations");
    await app.keyboard.press("Escape");
    await studioShell(app).getByRole("button", { name: "Split at pauses" }).click();
    await expect(studioShell(app)).toHaveAttribute("data-page", "split");
  });

  test("S3 [ and ] select the start and end marker (the trim markers on the edit page)", async ({
    app,
  }) => {
    await app.keyboard.press("BracketRight");
    await expect(statusbar(app)).toContainText("Active handle: Crop OUT");
    await app.keyboard.press("BracketLeft");
    await expect(statusbar(app)).toContainText("Active handle: Crop IN");

    await openPage(app, "loop");
    await app.keyboard.press("BracketRight");
    await expect(statusbar(app)).toContainText("Active marker: Loop End");
    await app.keyboard.press("BracketLeft");
    await expect(statusbar(app)).toContainText("Active marker: Loop Start");
  });

  test("S4 arrows nudge the active marker 1 ms, Shift 10 ms", async ({ app }) => {
    await expect(trimStart(app)).toHaveValue(atMs(0));
    await app.keyboard.press("ArrowRight");
    await expect(trimStart(app)).toHaveValue(atMs(1));
    await app.keyboard.press("Shift+ArrowRight");
    await expect(trimStart(app)).toHaveValue(atMs(11));
    await app.keyboard.press("ArrowLeft");
    await expect(trimStart(app)).toHaveValue(atMs(10));
    await app.keyboard.press("Shift+ArrowLeft");
    await expect(trimStart(app)).toHaveValue(atMs(0));

    // The end marker: moving it left trims more off the end.
    await app.keyboard.press("BracketRight");
    await expect(trimEnd(app)).toHaveValue(outMs(0));
    await app.keyboard.press("ArrowLeft");
    await expect(trimEnd(app)).toHaveValue(outMs(1));
    await app.keyboard.press("Shift+ArrowLeft");
    await expect(trimEnd(app)).toHaveValue(outMs(11));
    await app.keyboard.press("ArrowRight");
    await expect(trimEnd(app)).toHaveValue(outMs(10));
    await expect(trimStart(app), "the start marker was not touched").toHaveValue(atMs(0));
  });

  test("S4 nudging the loop markers in Seamless Loop shows the new position", async ({ app }) => {
    await openPage(app, "loop");
    await expect(studioFront(app).locator(".sfx-hud-pill.start")).toContainText("S 0.000s");
    await app.keyboard.press("Shift+ArrowRight");
    await expect(studioFront(app).locator(".sfx-hud-pill.start")).toContainText("S 0.010s");
    await app.keyboard.press("BracketRight");
    const end = studioFront(app).locator(".sfx-hud-pill.end");
    const before = (await end.textContent()) ?? "";
    await app.keyboard.press("Shift+ArrowLeft");
    await expect(end).not.toHaveText(before);
    await expect(studioFront(app).locator(".sfx-hud-pill.start")).toContainText("S 0.010s");
  });

  test("S4 auto-repeat keeps nudging", async ({ app }) => {
    await holdKey(app, "ArrowRight", 6);
    await expect(trimStart(app)).toHaveValue(atMs(6));
    await app.keyboard.down("Shift");
    await holdKey(app, "ArrowRight", 3);
    await app.keyboard.up("Shift");
    await expect(trimStart(app)).toHaveValue(atMs(36));
  });

  test("S6 S auditions the loop seam", async ({ app }) => {
    await openPage(app, "loop");
    await expect(studioPlayButton(app)).not.toHaveClass(/playing/);
    await app.keyboard.press("s");
    await expect(studioPlayButton(app)).toHaveClass(/playing/);
    await expect(statusbar(app)).toContainText("Playing across the loop join");
  });

  test("S6 S and the Test Seam button are Seamless Loop only", async ({ app }) => {
    const testSeam = app.getByRole("button", { name: "Test Seam" });
    // Nudging a loop marker enables the loop; the button must still stay in its module.
    await openPage(app, "loop");
    await app.keyboard.press("ArrowRight");
    await expect(testSeam).toBeVisible();
    for (const go of [
      () => showTab(app, "Edit"),
      () => showTab(app, "Create"),
      () => openPage(app, "variations"),
    ]) {
      await go();
      await expect(testSeam).toHaveCount(0);
      await app.keyboard.press("s");
      await expect(studioPlayButton(app)).not.toHaveClass(/playing/);
    }
    await openPage(app, "loop");
    await expect(testSeam).toBeVisible();
  });

  test("S3/S4/S6 marker keys and F do nothing on the Variations page; F not on the edit page", async ({
    app,
  }) => {
    await openPage(app, "variations");
    for (const code of ["BracketLeft", "ArrowRight", "KeyF"]) {
      expect(await keydownPrevented(app, { code, key: code === "KeyF" ? "f" : code })).toBe(false);
    }
    await expect(statusbar(app)).not.toContainText(/find loops/i);
    await expect(statusbar(app)).not.toContainText(/nudge/i);
    await app.keyboard.press("Escape");
    await showTab(app, "Create");
    expect(await keydownPrevented(app, { code: "KeyF", key: "f" })).toBe(false);
    await expect(statusbar(app)).not.toContainText(/find loops/i);
  });

  test("S3/S4 the trim markers work on the Create tab too", async ({ app }) => {
    await showTab(app, "Create");
    await app.keyboard.press("Shift+ArrowRight");
    await expect(trimStart(app)).toHaveValue(atMs(10));
    await app.keyboard.press("c");
    await app.keyboard.press("BracketRight");
    await app.keyboard.press("ArrowLeft");
    await expect(trimEnd(app)).toHaveValue(outMs(1));
  });

  test("S6 F runs the loop search", async ({ app }) => {
    await countLoopSearches(app);
    await openPage(app, "loop");
    await app.keyboard.press("f");
    await expect.poll(() => loopSearchCount(app)).toBe(1);
    // The search completes and reports something.
    await expect(statusbar(app)).not.toContainText(/Finding loop/, { timeout: 15_000 });
  });

  test("S6 Home restarts the loop", async ({ app }) => {
    await openPage(app, "loop");
    await app.keyboard.press("Space");
    await expect(studioPlayButton(app)).toHaveClass(/playing/);
    await expect(timeNow(app)).not.toHaveText("0:00.00", { timeout: AUDIO_CLOCK_START_MS });
    await app.keyboard.press("Space"); // pause with the playhead parked mid-file
    await expect(studioPlayButton(app)).not.toHaveClass(/playing/);
    const parked = await timeNow(app).textContent();
    expect(parked).not.toBe("0:00.00");

    await app.keyboard.press("Home");
    await expect(timeNow(app)).toHaveText("0:00.00");
  });

  test("S6 Home while playing keeps playing from the start", async ({ app }) => {
    await app.keyboard.press("Space");
    await expect(studioPlayButton(app)).toHaveClass(/playing/);
    await expect
      .poll(async () => (await timeNow(app).textContent()) !== "0:00.00")
      .toBe(true);
    await app.keyboard.press("Home");
    await expect(studioPlayButton(app)).toHaveClass(/playing/);
  });

  test("S11 Ctrl/Cmd/Alt chords are not handled and not preventDefault'd", async ({ app }) => {
    const chords = [
      { key: "1", code: "Digit1", ctrlKey: true },
      { key: "2", code: "Digit2", metaKey: true },
      { key: "3", code: "Digit3", altKey: true },
      { key: "ArrowLeft", code: "ArrowLeft", metaKey: true },
      { key: "ArrowRight", code: "ArrowRight", ctrlKey: true },
      { key: "ArrowRight", code: "ArrowRight", altKey: true },
      { key: " ", code: "Space", ctrlKey: true },
      { key: "f", code: "KeyF", ctrlKey: true },
      { key: "f", code: "KeyF", altKey: true },
      { key: "s", code: "KeyS", altKey: true },
      { key: "[", code: "BracketLeft", ctrlKey: true },
      { key: "Home", code: "Home", metaKey: true },
      { key: "z", code: "KeyZ", altKey: true },
    ];
    await countLoopSearches(app);
    for (const c of chords) {
      expect(await keydownPrevented(app, c), JSON.stringify(c)).toBe(false);
    }
    // And nothing happened.
    await expect(tab(app, "Edit")).toHaveAttribute("aria-selected", "true");
    await expect(trimStart(app)).toHaveValue(atMs(0));
    await expect(studioPlayButton(app)).not.toHaveClass(/playing/);
    await expect(saveDialog(app)).toHaveCount(0);
    expect(await loopSearchCount(app)).toBe(0);

    // Real keyboard too.
    await app.keyboard.press("Control+2");
    await app.keyboard.press("Alt+ArrowRight");
    await app.keyboard.press("Meta+ArrowLeft");
    await expect(tab(app, "Edit")).toHaveAttribute("aria-selected", "true");
    await expect(trimStart(app)).toHaveValue(atMs(0));
    await expect(studioShell(app)).toBeVisible();
  });

  test("S12 Escape returns from Loop or Variations to the edit page, and does nothing there", async ({
    app,
  }) => {
    await openPage(app, "loop");
    await app.keyboard.press("Space");
    await expect(studioPlayButton(app)).toHaveClass(/playing/);
    await app.keyboard.press("Escape");
    await expect(studioShell(app)).toHaveAttribute("data-page", "edit");
    await expect(studioPlayButton(app), "leaving a page stops playback").not.toHaveClass(
      /playing/
    );
    await openPage(app, "variations");
    await app.keyboard.press("Escape");
    await expect(studioShell(app)).toHaveAttribute("data-page", "edit");
    expect(await keydownPrevented(app, { key: "Escape", code: "Escape" })).toBe(false);
    await expect(studioShell(app)).toBeVisible();
    await expect(row(app, 0)).toBeHidden();
  });
});

test.describe("Studio, save chord (S5)", () => {
  test("S5 Ctrl+S and Cmd+S open the save dialog for a library file", async ({ app }) => {
    await openStudioEdited(app);
    await app.keyboard.press("Control+s");
    await expect(saveDialog(app)).toBeVisible();
    await app.keyboard.press("Escape");
    await expect(saveDialog(app)).toHaveCount(0);
    await app.keyboard.press("Meta+s");
    await expect(saveDialog(app)).toBeVisible();
  });

  test("S5 the chord is preventDefault'd, including on auto-repeat, and does not stack dialogs", async ({
    app,
    api,
  }) => {
    await openStudioEdited(app);
    expect(await keydownPrevented(app, { key: "s", code: "KeyS", ctrlKey: true })).toBe(true);
    await expect(saveDialog(app)).toHaveCount(1);
    // Auto-repeat while the dialog is open: still blocked, no second dialog, no save.
    expect(
      await keydownPrevented(app, { key: "s", code: "KeyS", ctrlKey: true, repeat: true })
    ).toBe(true);
    await expect(saveDialog(app)).toHaveCount(1);
    expect(saveCalls(api)).toEqual([]);
  });

  test("S5 auto-repeat of the chord is blocked from the browser and opens nothing by itself", async ({
    app,
  }) => {
    await openStudio(app);
    expect(
      await keydownPrevented(app, { key: "s", code: "KeyS", ctrlKey: true, repeat: true })
    ).toBe(true);
    expect(
      await keydownPrevented(app, { key: "S", code: "KeyS", metaKey: true, repeat: true })
    ).toBe(true);
    await expect(saveDialog(app)).toHaveCount(0);
  });

  test.describe("audio still decoding", () => {
    test.use({ apiOptions: { hangAudio: true } });
    test("S5 the chord never reaches the browser while audio is still decoding", async ({
      app,
      api,
    }) => {
      await openStudio(app, { waitDecoded: false });
      await expect(downloadButton(app)).toBeDisabled();
      expect(await keydownPrevented(app, { key: "s", code: "KeyS", ctrlKey: true })).toBe(true);
      expect(await keydownPrevented(app, { key: "s", code: "KeyS", metaKey: true })).toBe(true);
      expect(
        await keydownPrevented(app, { key: "s", code: "KeyS", ctrlKey: true, repeat: true })
      ).toBe(true);
      await expect(saveDialog(app)).toHaveCount(0);
      expect(saveCalls(api)).toEqual([]);
    });
  });

  test("S5 Ctrl+Shift+S and Ctrl+Alt+S are not the save chord", async ({ app }) => {
    await openStudio(app);
    await app.keyboard.press("Control+Shift+S");
    await app.keyboard.press("Control+Alt+s");
    await expect(saveDialog(app)).toHaveCount(0);
    expect(
      await keydownPrevented(app, { key: "S", code: "KeyS", ctrlKey: true, shiftKey: true })
    ).toBe(false);
    expect(
      await keydownPrevented(app, { key: "s", code: "KeyS", ctrlKey: true, altKey: true })
    ).toBe(false);
    await expect(saveDialog(app)).toHaveCount(0);
  });

  test("S5 the chord is matched on the typed key, not the physical key", async ({ app }) => {
    await openStudioEdited(app);
    // Another layout: the typed "o" sits on the physical S position -> not a save.
    expect(await keydownPrevented(app, { key: "o", code: "KeyS", ctrlKey: true })).toBe(false);
    await expect(saveDialog(app)).toHaveCount(0);
    // The typed "s" sits on the physical O position -> save.
    expect(await keydownPrevented(app, { key: "s", code: "KeyO", ctrlKey: true })).toBe(true);
    await expect(saveDialog(app)).toBeVisible();
  });

  test("a file dropped on Find similar sounds searches by it and stays in the library", async ({
    app,
    api,
  }) => {
    await dropFile(app, "Find similar sounds", "ref.wav");
    await expect.poll(() => api.callsTo("POST /api/similar/upload").length).toBe(1);
    await expect(studioShell(app)).toHaveCount(0);
  });

  test("S5 a local file Ctrl+S opens Save with no folder chosen yet", async ({ app, api }) => {
    await dropFile(app, "Edit in Studio", "local.wav");
    await expect(studioShell(app)).toBeVisible();
    await addModule(app, "Gain");
    await expect(app.locator(".sfx-editor-filename")).toHaveText("local.wav");
    await app.keyboard.press("Control+s");
    await expect(saveDialog(app)).toBeVisible();
    const save = saveDialog(app).getByRole("button", { name: "Save", exact: true });
    await expect(save).toBeDisabled();
    await saveDialog(app).getByRole("button", { name: "Save into /lib/a" }).click();
    await expect(save).toBeEnabled();
    await save.click();
    await expect(saveDialog(app)).toHaveCount(0);
    const calls = saveCalls(api);
    expect(calls).toHaveLength(1);
    expect(calls[0]).toContain("POST /api/library/save?");
    expect(calls[0]).toContain("folder=%2Flib%2Fa");
    expect(calls[0]).not.toContain("source_file_id");
  });
});

test.describe("Studio, save chord without library folders (S5)", () => {
  test.use({ apiOptions: { roots: [] } });

  test("S5 with no library folders Ctrl+S opens the Download dialog instead", async ({
    app,
  }) => {
    await dropFile(app, "Edit in Studio", "local.wav");
    await expect(studioShell(app)).toBeVisible();
    await expect(app.getByRole("button", { name: "Save to Library" })).toHaveCount(0);
    await expect(downloadButton(app)).toBeEnabled();
    await expect(app.locator(".sfx-editor-filename")).toHaveText("local.wav");

    await app.keyboard.press("Control+s");
    await expect(downloadDialog(app)).toBeVisible();
    await expect(saveDialog(app)).toHaveCount(0);
    const download = app.waitForEvent("download");
    await app.keyboard.press("Enter");
    expect((await download).suggestedFilename()).toMatch(/^local.*\.wav$/);
    await expect(downloadDialog(app)).toHaveCount(0);
  });
});

test.describe("Studio, focused controls", () => {
  test.beforeEach(async ({ app }) => {
    await openStudio(app);
  });

  test("S7 a focused slider handles arrows/Home/End/PageUp/PageDown natively, without nudging a marker", async ({
    app,
  }) => {
    const gain = outputGain(app);
    await gain.focus();
    const value = async () => Number(await gain.inputValue());
    const min = Number(await gain.getAttribute("min"));
    const max = Number(await gain.getAttribute("max"));
    const step = Number(await gain.getAttribute("step"));
    const start = await value();

    await app.keyboard.press("ArrowRight");
    expect(await value()).toBeCloseTo(start + step, 5);
    await app.keyboard.press("ArrowUp");
    expect(await value()).toBeCloseTo(start + 2 * step, 5);
    await app.keyboard.press("ArrowLeft");
    await app.keyboard.press("ArrowDown");
    expect(await value()).toBeCloseTo(start, 5);
    await app.keyboard.press("End");
    expect(await value()).toBe(max);
    await app.keyboard.press("Home");
    expect(await value()).toBe(min);
    await app.keyboard.press("PageUp");
    expect(await value()).toBeGreaterThan(min);
    await app.keyboard.press("PageDown");
    expect(await value()).toBe(min);

    await expect(trimStart(app), "no marker nudge").toHaveValue(atMs(0));
    await expect(trimEnd(app), "no marker nudge").toHaveValue(outMs(0));
    await expect(studioPlayButton(app), "Home must not restart/play").not.toHaveClass(/playing/);
    await expect(gain).toBeFocused();
  });

  test("S21 the IN / OUT fields take a typed time on Enter or blur; Escape and junk revert", async ({
    app,
  }) => {
    const start = trimStart(app);
    await start.click();
    await countLoopSearches(app);
    await app.keyboard.press("Control+a");
    await app.keyboard.type("1.25");
    await app.keyboard.press("Enter");
    await expect(start).toHaveValue("1.250s");
    await expect(start).not.toBeFocused();

    const end = trimEnd(app);
    await end.click();
    await app.keyboard.press("Control+a");
    await app.keyboard.type("9000ms");
    await app.keyboard.press("Tab"); // blur commits too
    await expect(end).toHaveValue("9.000s");

    await start.click();
    await app.keyboard.press("Control+a");
    await app.keyboard.type("2");
    await app.keyboard.press("Escape");
    await expect(start).toHaveValue("1.250s");
    await expect(start).not.toBeFocused();

    await start.click();
    await app.keyboard.press("Control+a");
    await app.keyboard.type("soon");
    await app.keyboard.press("Enter");
    await expect(start).toHaveValue("1.250s");

    // Clamped: IN can't pass OUT, OUT can't pass the end of the file.
    await start.click();
    await app.keyboard.press("Control+a");
    await app.keyboard.type("50");
    await app.keyboard.press("Enter");
    // Stopped just before OUT (4 samples; both read 9.000s at ms precision).
    expect(Number((await start.inputValue()).replace("s", ""))).toBeLessThanOrEqual(9);
    await expect(end).toHaveValue("9.000s");
    await end.click();
    await app.keyboard.press("Control+a");
    await app.keyboard.type("99");
    await app.keyboard.press("Enter");
    await expect(end).toHaveValue("10.000s");
    // Typing never fired shortcuts (S10).
    expect(await loopSearchCount(app)).toBe(0);
    await expect(studioPlayButton(app)).not.toHaveClass(/playing/);
  });

  test("S21 Trim silence and Full length sit beside the IN / OUT fields", async ({ app }) => {
    const full = studioShell(app).getByRole("button", { name: "Full length" });
    await expect(full).toHaveCount(0);
    await trimStart(app).click();
    await app.keyboard.press("Control+a");
    await app.keyboard.type("2");
    await app.keyboard.press("Enter");
    await full.click();
    await expect(trimStart(app)).toHaveValue(atMs(0));
    await expect(full).toHaveCount(0);
    await expect(studioShell(app).getByRole("button", { name: "Trim silence" })).toBeEnabled();
  });

  test("S8 on a focused slider Space, C and Ctrl/Cmd+S still work", async ({ app }) => {
    await addModule(app, "Gain");
    const gain = outputGain(app);
    await gain.focus();
    const before = await gain.inputValue();

    await app.keyboard.press("Space");
    await expect(studioPlayButton(app)).toHaveClass(/playing/);
    await app.keyboard.press("Space");
    await expect(studioPlayButton(app)).not.toHaveClass(/playing/);

    await app.keyboard.press("Control+s");
    await expect(saveDialog(app)).toBeVisible();
    await app.keyboard.press("Escape");
    await expect(saveDialog(app)).toHaveCount(0);

    await gain.focus();
    await app.keyboard.press("Meta+s");
    await expect(saveDialog(app)).toBeVisible();
    await app.keyboard.press("Escape");

    await gain.focus();
    await app.keyboard.press("c");
    await expect(tab(app, "Create")).toHaveAttribute("aria-selected", "true");
    await app.keyboard.press("c");
    await expect(tab(app, "Edit")).toHaveAttribute("aria-selected", "true");
    await expect(outputGain(app)).toHaveValue(before);
  });

  test("S9 a focused checkbox toggles with Space and Enter, once per press, without playing", async ({
    app,
  }) => {
    await openPage(app, "loop");
    const cb = snapCheckbox(app);
    await expect(cb).toBeChecked(); // zero-crossing snap defaults to on
    await cb.focus();

    await app.keyboard.press("Space");
    await expect(cb).not.toBeChecked();
    await app.keyboard.press("Enter");
    await expect(cb).toBeChecked();
    await app.keyboard.press("Space");
    await expect(cb).not.toBeChecked();
    await expect(studioPlayButton(app), "Space on a checkbox must not play").not.toHaveClass(
      /playing/
    );
    await expect(studioShell(app)).toHaveAttribute("data-page", "loop");
  });

  test("S9 holding Space or Enter on a checkbox toggles it once", async ({ app }) => {
    await openPage(app, "loop");
    const cb = snapCheckbox(app);
    await cb.focus();
    await expect(cb).toBeChecked();
    await holdKey(app, "Space", 5);
    await expect(cb).not.toBeChecked();
    await holdKey(app, "Enter", 5);
    await expect(cb).toBeChecked();
  });

  test("S10 typing digits and letters in a knob's value field types them without shortcuts", async ({
    app,
  }) => {
    const input = await gainValueField(app);
    await expect(input).toBeFocused();
    await app.keyboard.press("Control+a");
    await countLoopSearches(app);
    await app.keyboard.type("1234");
    await expect(input).toHaveValue("1234");
    await app.keyboard.type("f", { delay: 0 });
    await app.keyboard.press("Home");
    await app.keyboard.press("BracketRight");
    await app.keyboard.press("Space");
    await expect(input).toBeFocused();
    await expect(tab(app, "Edit")).toHaveAttribute("aria-selected", "true");
    await expect(studioPlayButton(app)).not.toHaveClass(/playing/);
    await expect(saveDialog(app)).toHaveCount(0);
    expect(await loopSearchCount(app)).toBe(0);
    await expect(statusbar(app)).not.toContainText("Active handle");
  });

  test("S10 Ctrl/Cmd+S still opens save from a focused text field", async ({ app }) => {
    const input = await gainValueField(app);
    await input.focus();
    await app.keyboard.press("Control+s");
    await expect(saveDialog(app)).toBeVisible();
    await app.keyboard.press("Escape");
    await expect(saveDialog(app)).toHaveCount(0);
    // The value field closed when the dialog took focus: open it again.
    await moduleCard(app, "Gain").getByRole("button", { name: "Gain value, type to set" }).click();
    await moduleCard(app, "Gain").getByRole("textbox", { name: "Gain value" }).focus();
    await app.keyboard.press("Meta+s");
    await expect(saveDialog(app)).toBeVisible();
  });

  test("S10 typing in the dialog's filename field never switches module or fires shortcuts", async ({
    app,
  }) => {
    await addModule(app, "Gain");
    await countLoopSearches(app);
    await app.keyboard.press("Control+s");
    const name = saveDialog(app).getByLabel("Filename");
    await expect(name).toBeFocused();
    await app.keyboard.press("Control+a");
    await app.keyboard.type("s1f2 3e4 [x]");
    await expect(name).toHaveValue("s1f2 3e4 [x]");
    await expect(tab(app, "Edit")).toHaveAttribute("aria-selected", "true");
    await expect(studioPlayButton(app)).not.toHaveClass(/playing/);
    expect(await loopSearchCount(app)).toBe(0);
    await expect(saveDialog(app)).toBeVisible();
  });

  test("S12 Escape on a focused slider blurs it first, a second Escape goes back to the edit page", async ({
    app,
  }) => {
    await openPage(app, "loop");
    const crossfade = app.getByLabel("Crossfade (ms)", { exact: true });
    await crossfade.focus();
    await app.keyboard.press("Escape");
    await expect(crossfade).not.toBeFocused();
    await expect(studioShell(app)).toHaveAttribute("data-page", "loop");
    await app.keyboard.press("Escape");
    await expect(studioShell(app)).toHaveAttribute("data-page", "edit");
  });

  test("S12 Escape on a focused checkbox blurs it first, a second Escape goes back to the edit page", async ({
    app,
  }) => {
    await openPage(app, "loop");
    const cb = snapCheckbox(app);
    await cb.focus();
    await app.keyboard.press("Escape");
    await expect(cb).not.toBeFocused();
    await expect(studioShell(app)).toHaveAttribute("data-page", "loop");
    await app.keyboard.press("Escape");
    await expect(studioShell(app)).toHaveAttribute("data-page", "edit");
  });
});
