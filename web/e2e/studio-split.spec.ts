// Split page (P9, S18, S19) and zip downloads of several files (P10).
// Spec: docs/testing/keyboard-contract.md
import fs from "node:fs";
import type { Page } from "@playwright/test";
import {
  openDialogRow,
  expect,
  keydownPrevented,
  libraryTab,
  openFromCreate,
  openPage,
  openStudio,
  saveCalls,
  studioFront,
  studioShell,
  studioTab,
  test,
  usesSplitBackend,
} from "./fixtures";

usesSplitBackend();

const pieces = (page: Page) =>
  studioShell(page).getByRole("region", { name: "Pieces" }).getByRole("listitem");
const header = (page: Page) =>
  studioShell(page).getByRole("region", { name: "Pieces" }).locator(".sfx-rack-card-head .sfx-rack-hint");
const link = (page: Page, name: string) => studioShell(page).getByRole("button", { name, exact: true });
/** The page x of `s` seconds and the middle y on the waveform, for the fitted 10 s test file
 * (the view runs from -2% to 102% of its length). */
async function wavePoint(page: Page): Promise<{ xAt: (s: number) => number; y: number }> {
  const box = await studioFront(page).locator(".sfx-editor-wave-canvas").boundingBox();
  if (!box) throw new Error("no waveform");
  return { xAt: (s) => box.x + ((s / 10 + 0.02) / 1.04) * box.width, y: box.y + box.height / 2 };
}
const activePiece = (page: Page) => studioShell(page).locator(".sfx-split-row.active");

/** Open the Split page by its button. */
async function openSplit(page: Page): Promise<void> {
  await openStudio(page);
  await openFromCreate(page, "Split at pauses");
  await expect(studioShell(page)).toHaveAttribute("data-page", "split");
  await expect(pieces(page).first()).toBeVisible();
}

/** Names in a stored zip, read from its central directory. */
function zipNames(buf: Buffer): string[] {
  const eocd = buf.lastIndexOf(Buffer.from([0x50, 0x4b, 0x05, 0x06]));
  const count = buf.readUInt16LE(eocd + 10);
  let o = buf.readUInt32LE(eocd + 16);
  const names: string[] = [];
  for (let i = 0; i < count; i++) {
    const nameLen = buf.readUInt16LE(o + 28);
    const extra = buf.readUInt16LE(o + 30);
    const comment = buf.readUInt16LE(o + 32);
    names.push(buf.toString("utf8", o + 46, o + 46 + nameLen));
    o += 46 + nameLen + extra + comment;
  }
  return names;
}

test.describe("split page", () => {
  test.use({ apiOptions: { audioPauses: true } });

  test("P9 Split finds a piece per pause; Escape goes back", async ({
    app,
  }) => {
    await openStudio(app);
    await openPage(app, "split");
    await expect(studioShell(app)).toHaveAttribute("data-page", "split");
    await expect(studioShell(app).getByRole("region", { name: "Split" })).toBeVisible();
    await expect(pieces(app)).toHaveCount(4);
    await expect(pieces(app).first()).toContainText("snd0_01");
    await expect(app.getByRole("button", { name: "Download 4 files" })).toBeEnabled();

    // A minimum pause longer than every pause leaves one piece.
    await studioShell(app).getByLabel("Min pause").fill("1500");
    await expect(pieces(app)).toHaveCount(1);

    await app.keyboard.press("Escape"); // S12: the first Escape blurs the slider
    await app.keyboard.press("Escape");
    await expect(studioShell(app)).toHaveAttribute("data-page", "edit");
  });

  test("S18 arrows pick a piece, J joins it with the next and unjoins it, Reset cuts cuts again", async ({
    app,
  }) => {
    await openSplit(app);
    await expect(pieces(app)).toHaveCount(4);
    await expect(activePiece(app)).toContainText("snd0_01");

    expect(await keydownPrevented(app, { key: "ArrowRight", code: "ArrowRight" })).toBe(true);
    await expect(activePiece(app)).toContainText("snd0_02");
    await app.keyboard.press("ArrowLeft");
    await app.keyboard.press("ArrowLeft"); // stops at the first piece
    await expect(activePiece(app)).toContainText("snd0_01");

    expect(await keydownPrevented(app, { key: "j", code: "KeyJ" })).toBe(true);
    await expect(header(app)).toHaveText("4 pieces in 3 files");
    await expect(pieces(app)).toHaveCount(4); // joining removes no row
    await app.keyboard.press("j");
    await expect(header(app)).toHaveText("4 pieces");

    await app.keyboard.press("j");
    await expect(header(app)).toHaveText("4 pieces in 3 files");
    await link(app, "Join pieces 3 and 4").click();
    await expect(header(app)).toHaveText("4 pieces in 2 files");

    // The last piece has no next one.
    for (let i = 0; i < 3; i++) await app.keyboard.press("ArrowRight");
    await app.keyboard.press("j");
    await expect(header(app)).toHaveText("4 pieces in 2 files");

    await app.getByRole("button", { name: "Reset cuts" }).click();
    await expect(header(app)).toHaveText("4 pieces");
    await expect(app.getByRole("button", { name: "Reset cuts" })).toHaveCount(0);
  });

  test("S18 P9 joined pieces share one switch and name, keep their ranges, and a middle link splits them in two", async ({
    app,
  }) => {
    await openSplit(app);
    await expect(pieces(app)).toHaveCount(4);
    const times = () => pieces(app).locator(".sfx-split-time").allTextContents();
    const before = await times();
    const tops = () => pieces(app).evaluateAll((els) => els.map((e) => e.getBoundingClientRect().top));
    // The page slides in as it opens; measure once it has come to rest.
    await app.waitForFunction(() =>
      document.getAnimations().every((a) => a.playState !== "running" || a.effect?.getTiming().iterations === Infinity)
    );
    const at = await tops();
    for (const n of [1, 2, 3]) await link(app, `Join pieces ${n} and ${n + 1}`).click();
    await expect(header(app)).toHaveText("4 pieces in 1 file");
    expect(await times()).toEqual(before);
    expect(await tops()).toEqual(at);
    await expect(studioShell(app).getByRole("switch", { name: /^Include/ })).toHaveCount(1);
    await expect(app.getByRole("switch", { name: "Include joined pieces 1 to 4" })).toBeVisible();
    await expect(app.getByRole("button", { name: /^Rename/ })).toHaveCount(1);
    await expect(app.getByRole("button", { name: "Download 1 file" })).toBeEnabled();

    await link(app, "Unjoin pieces 2 and 3").click();
    await expect(header(app)).toHaveText("4 pieces in 2 files");
    await expect(app.getByRole("button", { name: "Play joined" })).toHaveCount(2);
    await expect(pieces(app).nth(0)).toContainText("snd0_01");
    await expect(pieces(app).nth(2)).toContainText("snd0_02");

    // Two files, each with the pause between its pieces in it.
    await app.getByRole("button", { name: "Download 2 files" }).click();
    const dlg = app.getByRole("dialog", { name: "Download pieces" });
    const download = app.waitForEvent("download");
    await dlg.getByRole("button", { name: "Download zip (2 files)" }).click();
    expect(zipNames(fs.readFileSync(await (await download).path()))).toEqual(["snd0_01.wav", "snd0_02.wav"]);
  });

  test("P9 the link between pieces: keyboard only, focus stays on it, hover previews the join", async ({
    app,
  }) => {
    await openSplit(app);
    await expect(pieces(app)).toHaveCount(4);
    const line = (name: string) =>
      link(app, name).evaluate((el) => {
        const s = getComputedStyle(el, "::before");
        return s.content === "none" ? "none" : s.borderTopStyle;
      });
    expect(await line("Join pieces 1 and 2")).toBe("none");
    await link(app, "Join pieces 1 and 2").hover();
    expect(await line("Join pieces 1 and 2")).toBe("dashed");
    await expect(link(app, "Join pieces 1 and 2")).toHaveAttribute("title", "Join these pieces (J)");
    await app.mouse.move(0, 0);
    expect(await line("Join pieces 1 and 2")).toBe("none");

    // The link follows the piece's play button in the Tab order.
    await app.getByRole("button", { name: "Play piece 1" }).focus();
    await app.keyboard.press("Tab");
    await expect(link(app, "Join pieces 1 and 2")).toBeFocused();
    await app.keyboard.press("Enter");
    const joined = link(app, "Unjoin pieces 1 and 2");
    await expect(joined).toBeFocused();
    expect(await line("Unjoin pieces 1 and 2")).toBe("solid");
    await expect(joined).toHaveAttribute("title", "Unjoin these pieces (J)");
    await app.keyboard.press("Space");
    await expect(link(app, "Join pieces 1 and 2")).toBeFocused();
    await expect(app.getByRole("button", { name: "Play or pause preview" })).not.toHaveClass(/playing/);
  });

  test("P9 a line between files is as wide as a selected piece; none between joined ones", async ({
    app,
  }) => {
    await openSplit(app);
    await expect(pieces(app)).toHaveCount(4);
    await app.keyboard.press("j");
    await expect(header(app)).toHaveText("4 pieces in 3 files");
    const boxes = await pieces(app).evaluateAll((els) =>
      els.map((e) => {
        const line = getComputedStyle(e, "::after");
        const mark = getComputedStyle(e, "::before");
        return { line: line.content === "none" ? null : line.width, mark: mark.width };
      })
    );
    expect(boxes.map((b) => b.line !== null)).toEqual([false, true, true, false]);
    // Piece 3 is on its own: selected, it is marked over its whole row.
    expect(boxes[2].line).toBe(boxes[2].mark);
    // A joined piece is marked on its own side only: the name is the whole file's.
    expect(parseFloat(boxes[0].mark)).toBeLessThan(parseFloat(boxes[2].mark) / 2);
  });

  test("P9 a cut by hand can be joined and unjoined; a click on its line deletes it", async ({ app }) => {
    await openSplit(app);
    await expect(pieces(app)).toHaveCount(4);
    const { xAt, y } = await wavePoint(app);
    await app.mouse.dblclick(xAt(1.25), y);
    await expect(pieces(app)).toHaveCount(5);
    await link(app, "Join pieces 1 and 2").click();
    await expect(header(app)).toHaveText("5 pieces in 4 files · 1 placed by hand");
    await link(app, "Unjoin pieces 1 and 2").click();
    await expect(header(app)).toHaveText("5 pieces · 1 placed by hand");
    await link(app, "Join pieces 1 and 2").click();
    await expect(header(app)).toHaveText("5 pieces in 4 files · 1 placed by hand");
    await app.mouse.click(xAt(1.25), y);
    await expect(header(app)).toHaveText("4 pieces");
  });

  test("P9 cuts by hand in a joined pause join and unjoin like any other, and focus stays", async ({ app }) => {
    await openSplit(app);
    await expect(pieces(app)).toHaveCount(4);
    const { xAt, y } = await wavePoint(app);
    await link(app, "Join pieces 1 and 2").click();
    await expect(header(app)).toHaveText("4 pieces in 3 files");
    const pause = await pieces(app).locator(".sfx-split-time").allTextContents();
    const seconds = (t: string) => Number(t.replace("0:", "").replace(" s", ""));
    const from = seconds(pause[0]) + seconds(pause[1]); // the first piece's end
    const to = seconds(pause[2]); // the second one's start
    await app.mouse.dblclick(xAt(from + (to - from) * 0.25), y);
    await expect(header(app)).toHaveText(/ · 1 placed by hand$/);
    await app.mouse.dblclick(xAt(from + (to - from) * 0.75), y);
    await expect(header(app)).toHaveText("5 pieces · 2 placed by hand");
    const times = () => pieces(app).locator(".sfx-split-time").allTextContents();
    const before = await times();

    await link(app, "Join pieces 1 and 2").focus();
    await app.keyboard.press("Enter");
    await expect(header(app)).toHaveText("5 pieces in 4 files · 2 placed by hand");
    await expect(link(app, "Unjoin pieces 1 and 2")).toBeFocused();
    expect(await times()).toEqual(before);
    await app.keyboard.press("Enter");
    await expect(header(app)).toHaveText("5 pieces · 2 placed by hand");
    expect(await times()).toEqual(before);
  });

  test("P9 a moved automatic cut is no join: no group, and its old place cuts again on a click", async ({
    app,
  }) => {
    await openSplit(app);
    await expect(pieces(app)).toHaveCount(4);
    const { xAt, y } = await wavePoint(app);
    await app.mouse.move(xAt(2.5), y);
    await app.mouse.down();
    await app.mouse.move(xAt(3.0), y, { steps: 4 });
    await app.mouse.move(xAt(3.5), y, { steps: 4 });
    await app.mouse.up();
    await expect(header(app)).toHaveText("4 pieces · 1 placed by hand");
    await expect(app.getByRole("button", { name: "Play joined" })).toHaveCount(0);
    await app.mouse.click(xAt(2.5), y);
    await expect(header(app)).toHaveText("5 pieces · 1 placed by hand");
  });

  test("P9 cuts by hand: double-click adds one, drag moves it, click removes it; an automatic cut can be moved too", async ({
    app,
  }) => {
    await openSplit(app);
    await expect(pieces(app)).toHaveCount(4);
    const wave = studioFront(app).locator(".sfx-editor-wave-canvas");
    const box = await wave.boundingBox();
    if (!box) throw new Error("no waveform");
    // The 10 s test file, fitted: the view runs from -2% to 102% of its length.
    const xAt = (s: number) => box.x + ((s / 10 + 0.02) / 1.04) * box.width;
    const y = box.y + box.height / 2;
    const seconds = async (i: number) =>
      Number(((await pieces(app).nth(i).locator(".sfx-split-time").nth(1).textContent()) ?? "").replace(" s", ""));

    // Tone 1 runs 0.5-2.0 s; piece 1 is it with 0.15 s padding each side (0.35-2.15 s).
    await app.mouse.dblclick(xAt(1.25), y);
    await expect(pieces(app)).toHaveCount(5);
    await expect(app.getByText("· 1 placed by hand")).toBeVisible();
    await expect.poll(() => seconds(0)).toBeCloseTo(0.9, 1);

    // Drag the new cut 0.5 s later: piece 1 grows to ~1.4 s once the backend answers.
    await app.mouse.move(xAt(1.25), y);
    await app.mouse.down();
    await app.mouse.move(xAt(1.5), y, { steps: 4 });
    await app.mouse.move(xAt(1.75), y, { steps: 4 });
    await app.mouse.up();
    await expect(pieces(app)).toHaveCount(5);
    await expect.poll(() => seconds(0)).toBeCloseTo(1.4, 1);

    // A click on it removes it.
    await app.mouse.click(xAt(1.75), y);
    await expect(pieces(app)).toHaveCount(4);

    // The automatic cut between tones 1 and 2 sits mid-pause (2.5 s): dragged into tone 2
    // (3.5 s), piece 1 now runs from 0.35 s to the cut.
    await app.mouse.move(xAt(2.5), y);
    await app.mouse.down();
    await app.mouse.move(xAt(3.0), y, { steps: 4 });
    await app.mouse.move(xAt(3.5), y, { steps: 4 });
    await app.mouse.up();
    await expect(pieces(app)).toHaveCount(4);
    await expect.poll(() => seconds(0)).toBeCloseTo(3.15, 1);

    await app.getByRole("button", { name: "Reset cuts" }).click();
    await expect(pieces(app)).toHaveCount(4);
    await expect.poll(() => seconds(0)).toBeCloseTo(1.8, 1);
  });

  test("P9 a slider drag asks the backend one request at a time and settles on the last value", async ({
    app,
    api,
  }) => {
    await openSplit(app);
    await expect(pieces(app)).toHaveCount(4);
    api.fx.splitDelayMs = 150;
    const before = api.fx.splitCalls;
    const slider = studioShell(app).getByLabel("Min pause");
    await slider.focus();
    for (let i = 0; i < 30; i++) {
      await app.keyboard.press("ArrowRight"); // 10 ms a step: 600 -> 900 ms
    }
    await slider.fill("1500");
    await expect(pieces(app)).toHaveCount(1);
    expect(api.fx.splitMaxInFlight).toBe(1);
    // Most of the 31 settings were replaced while a request ran and never sent.
    expect(api.fx.splitCalls - before).toBeLessThan(15);
  });

  test("Fade: the length field follows the switch, and Download writes the faded pieces", async ({
    app,
    api,
  }) => {
    await openSplit(app);
    await expect(pieces(app)).toHaveCount(4);
    const toggle = studioShell(app).getByRole("switch", { name: "Fade piece edges" });
    const ms = studioShell(app).getByLabel("Fade length (ms)");
    await expect(toggle).toHaveAttribute("aria-checked", "true");
    await expect(ms).toBeEnabled();
    await ms.fill("25");
    await expect
      .poll(() => (api.fx.splitOutputCalls.at(-1) as { spec: object } | undefined)?.spec)
      .toMatchObject({ fade: true, fade_ms: 25 });
    await expect(app.getByRole("button", { name: "Download 4 files" })).toBeEnabled();

    // Off: the field is disabled in place, and the pieces are cut from the sound on screen.
    await toggle.click();
    await expect(toggle).toHaveAttribute("aria-checked", "false");
    await expect(ms).toBeDisabled();
    await expect(app.getByRole("button", { name: "Download 4 files" })).toBeEnabled();
  });

  test("S19 P plays the selected piece and stops at its end", async ({ app }) => {
    await openSplit(app);
    await expect(pieces(app)).toHaveCount(4);
    await app.keyboard.press("ArrowRight");
    expect(await keydownPrevented(app, { key: "p", code: "KeyP" })).toBe(true);
    const stop = app.getByRole("button", { name: "Stop piece 2" });
    await expect(stop).toBeVisible();
    // Piece 2 is 1.5 s of tone plus padding; it stops on its own well before the file ends.
    await expect(app.getByRole("button", { name: "Play piece 2" })).toBeVisible({ timeout: 5000 });
    await expect(app.getByRole("button", { name: "Play or pause preview" })).not.toHaveClass(
      /playing/
    );
  });

  test("S19 a joined piece plays alone; Play joined plays the file through its pauses", async ({ app }) => {
    await openSplit(app);
    await expect(pieces(app)).toHaveCount(4);
    await app.keyboard.press("j");
    const joined = app.getByRole("button", { name: "Play joined" });
    await expect(joined).toBeVisible();
    // 0.35 s to 4.65 s: both pieces and the pause between them.
    const length = studioShell(app).locator(".sfx-split-joined .sfx-rack-hint");
    await expect(length).toHaveText(/^4\.3\d s$/);
    await expect(length).toHaveAttribute("title", /including the pauses/);

    // P: the first piece only (1.8 s).
    const started = Date.now();
    await app.keyboard.press("p");
    await expect(app.getByRole("button", { name: "Stop piece 1" })).toBeVisible();
    await expect(app.getByRole("button", { name: "Play piece 1" })).toBeVisible({ timeout: 4000 });
    expect(Date.now() - started).toBeLessThan(3500);

    await joined.click();
    const stop = app.getByRole("button", { name: "Stop joined" });
    await expect(stop).toBeVisible();
    await app.waitForTimeout(2500); // past the first piece, into the pause and the second
    await expect(stop).toBeVisible();
    await stop.click();
    await expect(joined).toBeVisible();
    await expect(app.getByRole("button", { name: "Play or pause preview" })).not.toHaveClass(/playing/);
  });

  test("P9 S18 S19 a click on a shared name selects all its pieces; arrows, P and J follow", async ({ app }) => {
    await openSplit(app);
    await expect(pieces(app)).toHaveCount(4);
    await link(app, "Join pieces 2 and 3").click();
    await expect(header(app)).toHaveText("4 pieces in 3 files");
    const selected = () =>
      pieces(app).evaluateAll((els) => els.map((e) => (e.classList.contains("active") ? 1 : 0)).join(""));
    const name = pieces(app).nth(1).locator(".sfx-split-name");
    const readout = studioShell(app).locator(".sfx-editor-stage-hud-left");

    await pieces(app).nth(1).locator(".sfx-split-time").first().click();
    expect(await selected()).toBe("0100");
    const one = await readout.last().innerText();
    await name.click();
    expect(await selected()).toBe("0110");
    // The waveform's readout is the whole file's: as long as the length beside Play joined.
    const length = await pieces(app).nth(2).locator(".sfx-split-joined .sfx-rack-hint").innerText();
    expect(await readout.last().innerText()).not.toBe(one);
    await expect(readout.last()).toContainText(length);

    const whole = pieces(app).getByRole("button", { name: /joined$/ });
    await app.keyboard.press("p");
    await expect(whole).toHaveText("Stop joined");
    await app.keyboard.press("p");
    await expect(whole).toHaveText("Play joined");

    await app.keyboard.press("ArrowRight");
    expect(await selected()).toBe("0001");
    await name.click();
    await app.keyboard.press("ArrowLeft");
    expect(await selected()).toBe("1000");

    await name.click();
    await app.keyboard.press("j");
    await expect(header(app)).toHaveText("4 pieces in 2 files");
    await app.keyboard.press("j");
    await expect(header(app)).toHaveText("4 pieces in 3 files");
    expect(await selected()).toBe("0010");

    // Pointing at the shared side lights every row alike, also with one of them selected.
    await pieces(app).nth(1).locator(".sfx-split-time").first().click();
    await name.hover();
    const lit = await pieces(app).evaluateAll((els) => els.map((e) => getComputedStyle(e).backgroundColor));
    expect(lit[1]).toBe(lit[2]);
    expect(lit[1]).not.toBe(lit[0]);

    // The whole shared side counts: its left edge, the gap between two rows, the empty part.
    const a = (await pieces(app).nth(1).boundingBox())!;
    const b = (await pieces(app).nth(2).boundingBox())!;
    for (const [x, y] of [
      [a.x + 2, a.y + a.height / 2],
      [a.x + 200, (a.y + a.height + b.y) / 2],
      [a.x + 250, b.y + b.height / 2],
    ]) {
      await pieces(app).nth(0).locator(".sfx-split-time").first().click();
      expect(await selected()).toBe("1000");
      await app.mouse.click(x, y);
      expect(await selected()).toBe("0110");
    }

    // A piece on its own has nothing to share: its name selects it as before.
    await pieces(app).nth(0).locator(".sfx-split-name").click();
    expect(await selected()).toBe("1000");
  });

  test("T3 S18 a piece playing when the tab is left is stopped on return; arrows only select", async ({
    app,
  }) => {
    await openSplit(app);
    await expect(pieces(app)).toHaveCount(4);
    await app.keyboard.press("ArrowRight");
    await app.keyboard.press("p");
    await expect(app.getByRole("button", { name: "Stop piece 2" })).toBeVisible();
    await libraryTab(app).click();
    await studioTab(app).click();
    await expect(app.getByRole("button", { name: "Play piece 2" })).toBeVisible();
    await studioShell(app).focus();
    await app.keyboard.press("ArrowRight");
    await expect(app.getByRole("button", { name: /^Stop piece/ })).toHaveCount(0);
    await expect(app.getByRole("button", { name: "Play or pause preview" })).not.toHaveClass(
      /playing/
    );
  });

  test("T4 Split work done by hand is unsaved work: replacing the file offers Undo", async ({
    app,
  }) => {
    await openSplit(app);
    await expect(pieces(app)).toHaveCount(4);
    await app.keyboard.press("j");
    await expect(header(app)).toHaveText("4 pieces in 3 files");
    await app.keyboard.press("Alt+1");
    await app.keyboard.press("ArrowDown");
    await openStudio(app);
    const toast = app.locator(".sfx-undo-toast");
    await expect(toast).toContainText("Studio now holds snd1.wav.");
    await toast.getByRole("button", { name: "Undo" }).click();
    await expect(studioShell(app)).toHaveAttribute("data-page", "split");
    await expect(header(app)).toHaveText("4 pieces in 3 files");
  });

  test("P10 Download zips the pieces by default; unticked, each downloads on its own", async ({
    app,
  }) => {
    await openSplit(app);
    await expect(pieces(app)).toHaveCount(4);
    await app.getByRole("button", { name: "Download 4 files" }).click();
    const dlg = app.getByRole("dialog", { name: "Download pieces" });
    await openDialogRow(dlg, "Files");
    await expect(dlg.getByRole("list", { name: "Files" }).getByRole("listitem")).toHaveCount(4);
    const zipBox = dlg.getByRole("checkbox", { name: "Download as one zip file" });
    await expect(zipBox).toHaveAttribute("aria-checked", "true");
    await expect(dlg.getByLabel("Zip filename")).toHaveValue("snd0_pieces.zip");

    const download = app.waitForEvent("download");
    await dlg.getByRole("button", { name: "Download zip (4 files)" }).click();
    const dl = await download;
    expect(dl.suggestedFilename()).toBe("snd0_pieces.zip");
    await expect(dlg).toHaveCount(0);
    const buf = fs.readFileSync(await dl.path());
    expect(zipNames(buf)).toEqual(["snd0_01.wav", "snd0_02.wav", "snd0_03.wav", "snd0_04.wav"]);

    // The choice is remembered: unticked, the next download is four files.
    await app.getByRole("button", { name: "Download 4 files" }).click();
    await zipBox.click();
    await expect(dlg.getByLabel("Zip filename")).toHaveCount(0);
    const names: string[] = [];
    app.on("download", (d) => names.push(d.suggestedFilename()));
    await dlg.getByRole("button", { name: "Download 4 files" }).click();
    await expect.poll(() => names.length).toBe(4);
    await app.getByRole("button", { name: "Download 4 files" }).click();
    await expect(zipBox).toHaveAttribute("aria-checked", "false");
  });

  test("S28 the pencil names a piece; the name is its file name and survives setting changes", async ({
    app,
  }) => {
    await openSplit(app);
    await expect(pieces(app)).toHaveCount(4);
    const field = studioShell(app).getByRole("textbox", { name: "Name of piece 2" });

    // Enter keeps the name; the keys of the list type into the field.
    await app.getByRole("button", { name: "Rename piece 2" }).click();
    await expect(field).toBeFocused();
    await app.keyboard.type("Door/slam j p");
    await app.keyboard.press("Enter");
    await expect(field).toHaveCount(0);
    await expect(pieces(app)).toHaveCount(4);
    await expect(pieces(app).nth(1)).toContainText("Doorslam j p");
    await expect(pieces(app).nth(0)).toContainText("snd0_01");

    // Escape drops the change and leaves the page open.
    await app.getByRole("button", { name: "Rename piece 2" }).click();
    await app.keyboard.type("x");
    await app.keyboard.press("Escape");
    await expect(studioShell(app)).toHaveAttribute("data-page", "split");
    await expect(pieces(app).nth(1)).toContainText("Doorslam j p");

    // A repeated name is made unique; the other pieces keep their numbers.
    await app.getByRole("button", { name: "Rename piece 3" }).click();
    await app.keyboard.type("doorslam J p");
    await app.getByRole("textbox", { name: "Name of piece 3" }).blur();
    await expect(pieces(app).nth(2)).toContainText("doorslam J p_2");

    // The name stays on its piece when a setting moves the piece's edges.
    await studioShell(app).getByLabel("Padding").fill("300");
    await expect(pieces(app).nth(1)).toContainText("Doorslam j p");
    await expect(pieces(app).nth(3)).toContainText("snd0_04");

    // Downloaded under the new names.
    await app.getByRole("button", { name: "Download 4 files" }).click();
    const dlg = app.getByRole("dialog", { name: "Download pieces" });
    const download = app.waitForEvent("download");
    await dlg.getByRole("button", { name: "Download zip (4 files)" }).click();
    expect(zipNames(fs.readFileSync(await (await download).path()))).toEqual([
      "snd0_01.wav",
      "Doorslam j p.wav",
      "doorslam J p_2.wav",
      "snd0_04.wav",
    ]);
  });

  test("S28 P10 a joined file's name and left-out mark stay on its first piece when unjoined", async ({
    app,
  }) => {
    await openSplit(app);
    await expect(pieces(app)).toHaveCount(4);
    for (const n of [2, 3]) await link(app, `Join pieces ${n} and ${n + 1}`).click();
    await app.getByRole("button", { name: "Rename joined pieces 2 to 4" }).click();
    await app.keyboard.type("Door slam");
    await app.keyboard.press("Enter");
    await app.getByRole("switch", { name: "Include joined pieces 2 to 4" }).click();
    await expect(pieces(app).nth(1)).toContainText("Door slam");
    // The whole file is out, every piece of it dimmed.
    for (const i of [1, 2, 3]) await expect(pieces(app).nth(i)).toHaveClass(/left-out/);
    await expect(app.getByRole("button", { name: "Download 1 file" })).toBeEnabled();

    await link(app, "Unjoin pieces 2 and 3").click();
    await expect(pieces(app).nth(1)).toContainText("Door slam");
    await expect(pieces(app).nth(1)).toHaveClass(/left-out/);
    await expect(pieces(app).nth(2)).toContainText("snd0_03");
    await expect(pieces(app).nth(2)).not.toHaveClass(/left-out/);
  });

  test("S28 an empty name goes back to the default", async ({ app }) => {
    await openSplit(app);
    await app.getByRole("button", { name: "Rename piece 1" }).click();
    await app.keyboard.type("intro");
    await app.keyboard.press("Enter");
    await expect(pieces(app).first()).toContainText("intro");
    await app.getByRole("button", { name: "Rename piece 1" }).click();
    await app.keyboard.press("Control+A");
    await app.keyboard.press("Backspace");
    await app.keyboard.press("Enter");
    await expect(pieces(app).first()).toContainText("snd0_01");
  });

  test("P10 a piece switched off is left out of Download, keeping the other names", async ({
    app,
  }) => {
    await openSplit(app);
    await expect(pieces(app)).toHaveCount(4);
    const include2 = app.getByRole("switch", { name: "Include piece 2" });
    await expect(include2).toHaveAttribute("aria-checked", "true");
    await include2.click();
    await expect(include2).toHaveAttribute("aria-checked", "false");
    await expect(pieces(app).nth(1)).toHaveClass(/left-out/);
    await expect(app.getByText("· 1 left out")).toBeVisible();
    await expect(pieces(app)).toHaveCount(4); // still listed

    await app.getByRole("button", { name: "Download 3 files" }).click();
    const dlg = app.getByRole("dialog", { name: "Download pieces" });
    await openDialogRow(dlg, "Files");
    await expect(dlg.getByRole("list", { name: "Files" }).getByRole("listitem")).toHaveCount(3);
    const download = app.waitForEvent("download");
    await dlg.getByRole("button", { name: "Download zip (3 files)" }).click();
    const buf = fs.readFileSync(await (await download).path());
    expect(zipNames(buf)).toEqual(["snd0_01.wav", "snd0_03.wav", "snd0_04.wav"]);

    // Back in: all four again.
    await include2.click();
    await expect(app.getByRole("button", { name: "Download 4 files" })).toBeVisible();
  });

  test("P10 Save to Library saves every piece as its own file", async ({ app, api }) => {
    await openSplit(app);
    await expect(pieces(app)).toHaveCount(4);
    await app.getByRole("button", { name: "Save to Library" }).click();
    const dlg = app.getByRole("dialog", { name: "Save pieces to library" });
    await expect(dlg.getByRole("checkbox", { name: "Download as one zip file" })).toHaveCount(0);
    await dlg.getByRole("button", { name: "Save 4 files" }).click();
    await expect(dlg).toHaveCount(0);
    expect(saveCalls(api)).toHaveLength(4);
    expect(saveCalls(api)[0]).toContain("name=snd0_01");
    // Each piece says where it starts in the source, so its metadata can follow it.
    const starts = saveCalls(api).map((c) =>
      Number(new URLSearchParams(c.split("?")[1]).get("source_start_s"))
    );
    expect(starts.every((t, i) => i === 0 || t > starts[i - 1])).toBe(true);
  });
});

test.describe("split page as one file", () => {
  test.use({ apiOptions: { audioPauses: true } });

  test("P10 One file with markers downloads the whole sound as one WAV, a marker per piece", async ({
    app,
    api,
  }) => {
    await openSplit(app);
    await expect(pieces(app)).toHaveCount(4);
    await app.getByRole("button", { name: "Download 4 files" }).click();
    const dlg = app.getByRole("dialog", { name: "Download pieces" });
    const output = dlg.getByRole("group", { name: "Output" });
    const separate = output.getByRole("button", { name: "Separate files" });
    await expect(separate).toHaveAttribute("aria-pressed", "true");
    await openDialogRow(dlg, "Format");
    const formats = dlg.getByRole("group", { name: "Format" });
    const fmt = (name: string) => formats.getByRole("button", { name, exact: true });
    await fmt("FLAC").click();
    const oneFile = output.getByRole("button", { name: "One file with markers" });
    await oneFile.click();
    // Markers live in WAV only: the format moves to WAV and the others wait in place.
    await expect(oneFile).toBeFocused();
    await expect(fmt("WAV")).toHaveAttribute("aria-pressed", "true");
    await expect(fmt("FLAC")).toBeDisabled();
    await expect(dlg.getByRole("list", { name: "Files" })).toHaveCount(0);
    await expect(dlg.getByLabel("Filename")).toHaveValue("snd0_pieces.wav");

    const request = app.waitForRequest((r) => r.url().includes("/api/transcode"));
    const download = app.waitForEvent("download");
    await expect(dlg.getByRole("button", { name: "Download", exact: true })).not.toHaveAttribute("aria-disabled", "true"); // the faded audio is ready
    await dlg.getByRole("button", { name: "Download", exact: true }).click();
    expect((await download).suggestedFilename()).toBe("snd0_pieces.wav");
    const body = (await request).postDataBuffer()?.toString("latin1") ?? "";
    expect(body).toContain('name="markers"');
    for (const name of ["snd0_01", "snd0_02", "snd0_03", "snd0_04"]) {
      expect(body).toContain(`"label":"${name}"`);
    }
    expect(api.callsTo("POST /api/transcode")).toHaveLength(1);
    expect(api.callsTo("POST /api/transcode")[0]).toContain("format=wav");

    // The choice is kept (the button says one download); back to separate files, the
    // remembered format is FLAC again and every format is open.
    await app.getByRole("button", { name: "Download", exact: true }).click();
    await expect(oneFile).toHaveAttribute("aria-pressed", "true");
    await separate.click();
    await openDialogRow(dlg, "Format");
    await openDialogRow(dlg, "Files");
    await expect(fmt("FLAC")).toBeEnabled();
    await expect(fmt("FLAC")).toHaveAttribute("aria-pressed", "true");
    await expect(dlg.getByRole("list", { name: "Files" })).toContainText("snd0_01.flac");
  });

  test("P10 One file with markers cuts a left-out piece out of the sound", async ({ app }) => {
    await openSplit(app);
    await expect(pieces(app)).toHaveCount(4);
    /** Download as one file; the upload's RIFF size and its marker labels and positions. */
    const downloadOne = async (opener: string) => {
      await app.getByRole("button", { name: opener, exact: true }).click();
      const dlg = app.getByRole("dialog", { name: "Download pieces" });
      const output = dlg.getByRole("group", { name: "Output" });
      await output.getByRole("button", { name: "One file with markers" }).click();
      const request = app.waitForRequest((r) => r.url().includes("/api/transcode"));
      const download = app.waitForEvent("download");
      await expect(dlg.getByRole("button", { name: "Download", exact: true })).not.toHaveAttribute("aria-disabled", "true"); // the faded audio is ready
      await dlg.getByRole("button", { name: "Download", exact: true }).click();
      await download;
      const body = (await request).postDataBuffer() ?? Buffer.alloc(0);
      const riff = body.indexOf("RIFF");
      const json = /name="markers"\r\n\r\n(.*?)\r\n/s.exec(body.toString("latin1"))?.[1] ?? "[]";
      return {
        size: body.readUInt32LE(riff + 4),
        markers: JSON.parse(json) as { at: number; label: string }[],
      };
    };
    const all = await downloadOne("Download 4 files");
    expect(all.markers.map((m) => m.label)).toEqual(["snd0_01", "snd0_02", "snd0_03", "snd0_04"]);

    await app.getByRole("switch", { name: "Include piece 2" }).click();
    const cut = await downloadOne("Download");
    expect(cut.markers.map((m) => m.label)).toEqual(["snd0_01", "snd0_03", "snd0_04"]);
    // Piece 2 and the pause after it are gone: the later pieces move up by that much.
    const removed = all.markers[2].at - all.markers[1].at;
    expect(cut.markers[1].at).toBe(all.markers[2].at - removed);
    expect(cut.markers[2].at).toBe(all.markers[3].at - removed);
    expect(cut.size).toBeLessThan(all.size);
  });

  test("P10 One file with markers saves one file to the library", async ({ app, api }) => {
    await openSplit(app);
    await expect(pieces(app)).toHaveCount(4);
    await app.getByRole("button", { name: "Save to Library" }).click();
    const dlg = app.getByRole("dialog", { name: "Save pieces to library" });
    const output = dlg.getByRole("group", { name: "Output" });
    await output.getByRole("button", { name: "One file with markers" }).click();
    await expect(dlg.getByRole("checkbox", { name: "Replace file if it already exists" })).toBeVisible();
    await dlg.getByRole("button", { name: "Save", exact: true }).click();
    await expect(dlg).toHaveCount(0);
    expect(saveCalls(api)).toHaveLength(1);
    expect(saveCalls(api)[0]).toContain("name=snd0_pieces");
    expect(saveCalls(api)[0]).toContain("format=wav");
  });
});

test("P10 Variations takes download as one zip by default", async ({ app }) => {
  await openStudio(app);
  await openFromCreate(app, "Create variations");
  await expect(studioShell(app)).toHaveAttribute("data-page", "variations");
  await app.keyboard.press("g");
  await expect(app.getByRole("button", { name: "Download 6 files" })).toBeEnabled();
  await app.getByRole("button", { name: "Download 6 files" }).click();
  const dlg = app.getByRole("dialog", { name: "Download takes" });
  const download = app.waitForEvent("download");
  await dlg.getByRole("button", { name: "Download zip (6 files)" }).click();
  const dl = await download;
  expect(dl.suggestedFilename()).toBe("snd0_takes.zip");
  expect(zipNames(fs.readFileSync(await dl.path()))).toHaveLength(6);
});
