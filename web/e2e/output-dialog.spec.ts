// Save / Download dialog: output format choice (WAV, FLAC, MP3, OGG, Opus).
import type { Page } from "@playwright/test";
import {
  downloadButton,
  downloadDialog,
  expect,
  inspector,
  keydownPrevented,
  openDialogRow,
  openFromCreate,
  openStudioEdited,
  renderSettled,
  saveCalls,
  saveDialog,
  studioShell,
  test,
  usesSplitBackend,
} from "./fixtures";

usesSplitBackend();

const pill = (dialog: ReturnType<typeof saveDialog>, group: string, name: string) =>
  dialog.getByRole("group", { name: group }).getByRole("button", { name, exact: true });

async function clearStoredFormat(page: Page): Promise<void> {
  await page.evaluate(() => window.localStorage.removeItem("sfx.studio.outputSpec"));
}

test("choosing a format updates the filename and is sent with the save", async ({ app, api }) => {
  await clearStoredFormat(app);
  await openStudioEdited(app);
  await app.getByRole("button", { name: "Save to Library" }).click();
  const dlg = saveDialog(app);
  const name = dlg.getByLabel("Filename");
  await expect(name).toHaveValue(/\.wav$/);
  await openDialogRow(dlg, "Format");
  // Source is the default; the mock's library WAV is 16-bit, 44.1 kHz.
  await expect(pill(dlg, "Bit depth", "16-bit (same as source)")).toHaveAttribute("aria-pressed", "true");

  await pill(dlg, "Format", "FLAC").click();
  await expect(name).toHaveValue(/\.flac$/);
  await pill(dlg, "Format", "MP3").click();
  await expect(name).toHaveValue(/\.mp3$/);
  await expect(dlg.getByRole("group", { name: "Bit depth" })).toHaveCount(0);
  await pill(dlg, "Bitrate", "320").click();

  await dlg.getByRole("button", { name: "Save", exact: true }).click();
  await expect(dlg).toHaveCount(0);
  const calls = saveCalls(api);
  expect(calls).toHaveLength(1);
  expect(calls[0]).toContain("format=mp3");
  expect(calls[0]).toContain("bitrate=320");
});

test("Download opens a dialog and downloads in the chosen format", async ({ app, api }) => {
  await clearStoredFormat(app);
  await openStudioEdited(app);
  await downloadButton(app).click();
  const dlg = downloadDialog(app);
  await expect(dlg).toBeVisible();
  await expect(dlg.getByRole("checkbox")).toHaveCount(0); // no "replace" on a download

  await openDialogRow(dlg, "Format");
  await pill(dlg, "Format", "FLAC").click();
  await dlg.getByLabel("Filename").fill("my take");
  const download = app.waitForEvent("download");
  await dlg.getByRole("button", { name: "Download", exact: true }).click();
  expect((await download).suggestedFilename()).toBe("my take.flac");
  await expect(dlg).toHaveCount(0);
  expect(api.callsTo("POST /api/transcode")).toHaveLength(1);
});

test("a 16-bit WAV download is encoded by the backend, not the browser", async ({ app, api }) => {
  await clearStoredFormat(app);
  await openStudioEdited(app);
  await downloadButton(app).click();
  const dlg = downloadDialog(app);
  await openDialogRow(dlg, "Format");
  await pill(dlg, "Bit depth", "16-bit (same as source)").click();
  const download = app.waitForEvent("download");
  await dlg.getByRole("button", { name: "Download", exact: true }).click();
  expect((await download).suggestedFilename()).toMatch(/\.wav$/);
  const calls = api.callsTo("POST /api/transcode");
  expect(calls).toHaveLength(1);
  expect(calls[0]).toContain("format=wav");
  expect(calls[0]).toContain("bit_depth=16");
});

test("a download names its library source and where it starts in it", async ({ app, api }) => {
  await clearStoredFormat(app);
  await openStudioEdited(app);
  const start = app.getByLabel("Trim start", { exact: true });
  await start.click();
  await app.keyboard.press("Control+a");
  await app.keyboard.type("1.25");
  await app.keyboard.press("Enter");
  await expect(start).toHaveValue("1.250s");
  await renderSettled(app);

  await downloadButton(app).click();
  let download = app.waitForEvent("download");
  await downloadDialog(app).getByRole("button", { name: "Download", exact: true }).click();
  await download;
  const edit = new URLSearchParams(api.callsTo("POST /api/transcode")[0].split("?")[1]);
  expect(edit.get("source_file_id")).toBe("f0");
  expect(Number(edit.get("source_start_s"))).toBeCloseTo(1.25, 3);
  expect(edit.get("loop")).toBe("false");

  // A loop starts later in the source and says it is a loop.
  await openFromCreate(app, "Create loop");
  await downloadButton(app).click();
  download = app.waitForEvent("download");
  await downloadDialog(app).getByRole("button", { name: "Download", exact: true }).click();
  await download;
  const loop = new URLSearchParams(api.callsTo("POST /api/transcode")[1].split("?")[1]);
  expect(loop.get("loop")).toBe("true");
  expect(Number(loop.get("source_start_s"))).toBeGreaterThanOrEqual(1.25);
});

test("only an exported format is remembered; one picked and cancelled is forgotten", async ({
  app,
}) => {
  await clearStoredFormat(app);
  await openStudioEdited(app);
  const dlg = downloadDialog(app);
  await downloadButton(app).click();
  await openDialogRow(dlg, "Format");
  await pill(dlg, "Format", "Opus").click();
  await app.keyboard.press("Escape");
  await expect(dlg).toHaveCount(0);

  // Cancelled: the next dialog starts on WAV again.
  await app.getByRole("button", { name: "Save to Library" }).click();
  await expect(saveDialog(app).getByLabel("Filename")).toHaveValue(/\.wav$/);
  await openDialogRow(saveDialog(app), "Format");
  await expect(pill(saveDialog(app), "Format", "WAV")).toHaveAttribute("aria-pressed", "true");
  await saveDialog(app).getByRole("button", { name: "Cancel" }).click();

  // Downloaded as OGG: the next dialog starts on OGG.
  await downloadButton(app).click();
  await openDialogRow(dlg, "Format");
  await pill(dlg, "Format", "OGG").click();
  const download = app.waitForEvent("download");
  await dlg.getByRole("button", { name: "Download", exact: true }).click();
  await download;
  await expect(dlg).toHaveCount(0);
  await app.getByRole("button", { name: "Save to Library" }).click();
  await openDialogRow(saveDialog(app), "Format");
  await expect(pill(saveDialog(app), "Format", "OGG")).toHaveAttribute("aria-pressed", "true");
  await expect(saveDialog(app).getByLabel("Filename")).toHaveValue(/\.ogg$/);
});

test("Source bit depth and rate become the source's values for the chosen format", async ({
  app,
  api,
}) => {
  // "Source" (null) is stored like any other choice; the mock's library WAV is 16-bit, 44.1 kHz.
  await app.evaluate(() =>
    window.localStorage.setItem(
      "sfx.studio.outputSpec",
      JSON.stringify({ format: "flac", bitDepth: null, bitrate: 192, sampleRate: null })
    )
  );
  await openStudioEdited(app);
  await downloadButton(app).click();
  const dlg = downloadDialog(app);
  let download = app.waitForEvent("download");
  await dlg.getByRole("button", { name: "Download", exact: true }).click();
  await download;
  const flac = api.callsTo("POST /api/transcode")[0];
  expect(flac).toContain("bit_depth=16");
  expect(flac).not.toContain("sample_rate=");

  await downloadButton(app).click();
  await openDialogRow(dlg, "Format");
  await expect(pill(dlg, "Bit depth", "16-bit (same as source)")).toHaveAttribute("aria-pressed", "true");
  await pill(dlg, "Format", "Opus").click();
  await expect(dlg.getByRole("button", { name: "Sample rate" })).toHaveText("48 kHz (source: 44.1 kHz)");
  download = app.waitForEvent("download");
  await dlg.getByRole("button", { name: "Download", exact: true }).click();
  await download;
  expect(api.callsTo("POST /api/transcode")[1]).toContain("sample_rate=48000"); // no 44.1 kHz
});

test.describe("format list not loaded", () => {
  test.use({ apiOptions: { formatsFailures: 1 } });

  test("a failed load is reported, and Download loads it again and opens", async ({ app, api }) => {
    await openStudioEdited(app);
    await expect(app.getByRole("alert")).toContainText("Output formats failed to load");
    await downloadButton(app).click();
    await expect(downloadDialog(app)).toBeVisible();
    expect(api.callsTo("GET /api/output-formats")).toHaveLength(2);
  });
});

test.describe("slow encode", () => {
  test.use({ apiOptions: { saveDelayMs: 1200 } });

  test("the dialog locks at once and shows a spinner only after a delay", async ({ app, api }) => {
    await clearStoredFormat(app);
    await openStudioEdited(app);
    await downloadButton(app).click();
    const dlg = downloadDialog(app);
    await openDialogRow(dlg, "Format");
    await pill(dlg, "Format", "FLAC").click();
    const download = app.waitForEvent("download");
    await dlg.getByRole("button", { name: "Download", exact: true }).click();

    // Locked immediately: no second request, no format change, no closing.
    const confirm = dlg.locator(".ds-dialog-foot .ds-btn-primary");
    await expect(confirm).toHaveAttribute("aria-disabled", "true");
    await expect(pill(dlg, "Format", "MP3")).toBeDisabled();
    await expect(dlg.getByRole("button", { name: "Cancel" })).toBeDisabled();
    await expect(dlg.locator(".sfx-btn-spinner")).toHaveCount(0);
    await confirm.click({ force: true });
    await app.keyboard.press("Escape");
    await expect(dlg).toBeVisible();

    // A slow encode gets the spinner, then the dialog closes when it lands.
    await expect(dlg.locator(".sfx-btn-spinner")).toBeVisible();
    await expect(confirm).toHaveText("Encoding…");
    await download;
    await expect(dlg).toHaveCount(0);
    expect(api.callsTo("POST /api/transcode")).toHaveLength(1);
  });
});

test.describe("dialog width", () => {
  test.use({ apiOptions: { audioPauses: true } });

  test("one width for every Save / Download dialog and format; only the height follows the content", async ({
    app,
  }) => {
    await clearStoredFormat(app);
    await openStudioEdited(app);
    const widthOf = async (dlg: ReturnType<typeof downloadDialog>) => {
      // Past the opening scale-in.
      await expect.poll(() => dlg.evaluate((e) => getComputedStyle(e).transform)).toBe("none");
      return Math.round((await dlg.boundingBox())?.width ?? 0);
    };
    await downloadButton(app).click();
    const single = downloadDialog(app);
    const first = await widthOf(single);
    await openDialogRow(single, "Format");
    for (const f of ["FLAC", "MP3", "WAV"]) {
      await pill(single, "Format", f).click();
      expect(await widthOf(single), f).toBe(first);
    }
    await app.keyboard.press("Escape");

    // The pieces dialog lists files and a zip name: it used to be wider than the single one.
    await openFromCreate(app, "Split at pauses");
    await app.getByRole("button", { name: /^Download \d+ files$/ }).click();
    const pieces = app.getByRole("dialog", { name: "Download pieces" });
    expect(await widthOf(pieces)).toBe(first);
    await pieces.getByRole("checkbox", { name: "Download as one zip file" }).click();
    expect(await widthOf(pieces)).toBe(first);
  });
});

test("Format, Files and Included start folded and show their current values", async ({
  app,
  api,
}) => {
  await clearStoredFormat(app);
  await openStudioEdited(app);
  await app.getByRole("button", { name: "Save to Library" }).click();
  const dlg = saveDialog(app);
  const formatRow = dlg.getByRole("button", { name: /^Format/ });
  await expect(formatRow).toHaveAttribute("aria-expanded", "false");
  await expect(formatRow).toContainText("WAV · 16-bit · 44.1 kHz");
  await expect(dlg.getByRole("group", { name: "Format" })).toHaveCount(0);

  await formatRow.click();
  await pill(dlg, "Format", "FLAC").click();
  await pill(dlg, "Bit depth", "16-bit (same as source)").click();
  await dlg.getByRole("button", { name: "Sample rate" }).click();
  await dlg.getByRole("option", { name: "48 kHz" }).click();
  await formatRow.click();
  await expect(formatRow).toContainText("FLAC · 16-bit · 48 kHz");

  await dlg.getByRole("button", { name: "Save", exact: true }).click();
  await expect(dlg).toHaveCount(0);
  expect(saveCalls(api)[0]).toContain("format=flac");
  expect(saveCalls(api)[0]).toContain("bit_depth=16");
  expect(saveCalls(api)[0]).toContain("sample_rate=48000");
});

test.describe("short window", () => {
  test.use({ apiOptions: { audioPauses: true }, viewport: { width: 1024, height: 560 } });

  test("the dialog never outgrows the window: the body scrolls, title and buttons stay", async ({
    app,
  }) => {
    await clearStoredFormat(app);
    await openStudioEdited(app);
    await openFromCreate(app, "Split at pauses");
    await app.getByRole("button", { name: "Save to Library" }).click();
    const dlg = app.getByRole("dialog", { name: "Save pieces to library" });
    // Opening lands on the first control: several files have no filename field.
    await expect(dlg.getByRole("button", { name: "Separate files" })).toBeFocused();
    await openDialogRow(dlg, "Files");
    await openDialogRow(dlg, "Format");
    await openDialogRow(dlg, "Included");
    await expect(dlg.getByText("Save pieces to library")).toBeInViewport({ ratio: 1 });
    await expect(dlg.getByRole("button", { name: /^Save \d+ files$/ })).toBeInViewport({ ratio: 1 });
    const body = dlg.locator(".ds-dialog-body");
    expect(await body.evaluate((e) => e.scrollHeight > e.clientHeight)).toBe(true);

    // The sample-rate list is not cut off by the scrolling body.
    await dlg.getByRole("button", { name: "Sample rate" }).click();
    const list = app.getByRole("listbox");
    await expect(list).toBeInViewport({ ratio: 1 });
    // Scrolling the body closes it instead of leaving it behind.
    await body.evaluate((e) => e.scrollBy(0, 40));
    await expect(list).toHaveCount(0);
  });
});

test("the value matching the source is one option, preselected and named as the source", async ({
  app,
}) => {
  await clearStoredFormat(app);
  await openStudioEdited(app);
  await downloadButton(app).click();
  const dlg = downloadDialog(app);
  await openDialogRow(dlg, "Format");
  const depths = dlg.getByRole("group", { name: "Bit depth" }).getByRole("button");
  await expect(depths).toHaveText(["16-bit (same as source)", "24-bit", "32 float"]);
  await expect(depths.first()).toHaveAttribute("aria-pressed", "true");
  const rate = dlg.getByRole("button", { name: "Sample rate" });
  await expect(rate).toHaveText("44.1 kHz (same as source)");
  await rate.click();
  await expect(app.getByRole("option", { name: /Source/ })).toHaveCount(0);
  await expect(app.getByRole("option", { name: "44.1 kHz (same as source)" })).toHaveCount(1);
  await app.keyboard.press("Escape");

  // A fixed value stays picked; the source's own option goes back to following the source.
  await depths.nth(1).click();
  await expect(depths.nth(1)).toHaveAttribute("aria-pressed", "true");
  await expect(depths.first()).toHaveAttribute("aria-pressed", "false");
  await depths.first().click();
  await expect(depths.first()).toHaveAttribute("aria-pressed", "true");
});

test.describe("Download from the library", () => {
  test("L25 the inspector's Download opens the dialog over the library and downloads the sound", async ({
    app,
    api,
  }) => {
    await clearStoredFormat(app);
    await inspector(app).getByRole("button", { name: "Download", exact: true }).click();
    const dlg = downloadDialog(app);
    await expect(dlg).toBeVisible();
    await expect(studioShell(app)).toHaveCount(0); // still the library
    await expect(dlg.getByLabel("Filename")).toHaveValue(/\.wav$/);
    await openDialogRow(dlg, "Format");
    await expect(pill(dlg, "Bit depth", "16-bit (same as source)")).toHaveAttribute(
      "aria-pressed",
      "true"
    );
    await pill(dlg, "Format", "FLAC").click();
    await expect(dlg.getByLabel("Filename")).toHaveValue(/\.flac$/);
    const download = app.waitForEvent("download");
    await dlg.getByRole("button", { name: "Download", exact: true }).click();
    expect((await download).suggestedFilename()).toMatch(/\.flac$/);
    await expect(dlg).toHaveCount(0);
    const calls = api.callsTo("POST /api/transcode");
    expect(calls).toHaveLength(1);
    expect(calls[0]).toContain("source_file_id=");
    expect(calls[0]).toContain("format=flac");
  });

  test("L25 Escape closes it and focus goes back to the Download button; Tab stays inside", async ({
    app,
  }) => {
    const button = inspector(app).getByRole("button", { name: "Download", exact: true });
    await button.focus();
    await app.keyboard.press("Enter");
    const dlg = downloadDialog(app);
    await expect(dlg.getByLabel("Filename")).toBeFocused();
    for (let i = 0; i < 12; i++) {
      await app.keyboard.press("Tab");
      expect(await dlg.evaluate((el) => el.contains(document.activeElement))).toBe(true);
    }
    await app.keyboard.press("Escape");
    await expect(dlg).toHaveCount(0);
    await expect(button).toBeFocused();
  });

  test("L25 library shortcuts are inert while the dialog is open", async ({ app, api }) => {
    await inspector(app).getByRole("button", { name: "Download", exact: true }).click();
    await expect(downloadDialog(app)).toBeVisible();
    await app.keyboard.press("e");
    await app.keyboard.press("f");
    await expect(downloadDialog(app)).toBeVisible();
    await expect(studioShell(app)).toHaveCount(0);
    expect(api.callsTo("POST /api/commands/favorite")).toHaveLength(0);
  });

  test("L25 D7 Ctrl/Cmd+S is blocked while the dialog is open", async ({ app, api }) => {
    await inspector(app).getByRole("button", { name: "Download", exact: true }).click();
    const dlg = downloadDialog(app);
    await expect(dlg.getByLabel("Filename")).toBeFocused();
    for (const mod of [{ ctrlKey: true }, { metaKey: true }]) {
      expect(await keydownPrevented(app, { key: "s", code: "KeyS", ...mod })).toBe(true);
    }
    await app.keyboard.press("Control+s");
    await expect(dlg).toHaveCount(1);
    expect(api.callsTo("POST /api/transcode")).toHaveLength(0);
  });
});
