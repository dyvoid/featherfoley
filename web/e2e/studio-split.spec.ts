// Split page (P9, S18, S19) and zip downloads of several files (P10).
// Spec: docs/testing/keyboard-contract.md
import fs from "node:fs";
import type { Page } from "@playwright/test";
import {
  expect,
  keydownPrevented,
  openStudio,
  saveCalls,
  studioShell,
  test,
} from "./fixtures";

const pieces = (page: Page) =>
  studioShell(page).getByRole("region", { name: "Pieces" }).getByRole("listitem");
const activePiece = (page: Page) => studioShell(page).locator(".sfx-split-row.active");

/** Open the Split page by its button (P9 covers the Digit5 key). */
async function openSplit(page: Page): Promise<void> {
  await openStudio(page);
  await page.getByRole("button", { name: "Split at pauses" }).click();
  await expect(studioShell(page)).toHaveAttribute("data-page", "split");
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

  test("P9 S2 Digit5 opens Split, which finds a piece per pause; Escape goes back", async ({
    app,
  }) => {
    await openStudio(app);
    await app.keyboard.press("Digit5");
    await expect(studioShell(app)).toHaveAttribute("data-page", "split");
    await expect(studioShell(app).getByRole("region", { name: "Split" })).toBeVisible();
    await expect(pieces(app)).toHaveCount(4);
    await expect(pieces(app).first()).toContainText("snd0_01");
    await expect(app.getByRole("button", { name: "Download 4 files" })).toBeEnabled();

    // A minimum pause longer than every pause leaves one piece.
    await studioShell(app).getByLabel("Min Pause").fill("1500");
    await expect(pieces(app)).toHaveCount(1);

    await app.keyboard.press("Escape"); // S12: the first Escape blurs the slider
    await app.keyboard.press("Escape");
    await expect(studioShell(app)).toHaveAttribute("data-page", "edit");
  });

  test("S18 arrows pick a piece, J joins it with the next, Undo joins cuts again", async ({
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
    await expect(pieces(app)).toHaveCount(3);
    await expect(app.getByText("1 joined by hand")).toBeVisible();
    await app.getByRole("button", { name: "Join piece 2 with the next" }).click();
    await expect(pieces(app)).toHaveCount(2);

    await app.getByRole("button", { name: "Undo joins" }).click();
    await expect(pieces(app)).toHaveCount(4);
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

  test("P10 Download zips the pieces by default; unticked, each downloads on its own", async ({
    app,
  }) => {
    await openSplit(app);
    await expect(pieces(app)).toHaveCount(4);
    await app.getByRole("button", { name: "Download 4 files" }).click();
    const dlg = app.getByRole("dialog", { name: "Download pieces" });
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
  });
});

test("P10 Variations takes download as one zip by default", async ({ app }) => {
  await openStudio(app);
  await app.getByRole("button", { name: "Create variations" }).click();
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
