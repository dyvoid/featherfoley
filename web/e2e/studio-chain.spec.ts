// The Studio's effects chain on the Edit tab: module list keys (S22), undo / redo (S23) and
// the chain's behavior (P12). Spec: docs/testing/keyboard-contract.md
import type { Locator, Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import {
  addModule,
  downloadButton,
  expect,
  keydownPrevented,
  libraryTab,
  moduleCard,
  modulePicker,
  moduleRow,
  openStudio,
  renderSettled,
  setKnob,
  setTrimStart,
  studioPlayButton,
  studioShell,
  studioTab,
  test,
  trimStartField,
} from "./fixtures";

const rowNames = (page: Page) => studioShell(page).locator(".sfx-chain-row-name");
const names = async (page: Page) => (await rowNames(page).allTextContents()).map((t) => t.trim());
const rowName = (page: Page, label: string) =>
  studioShell(page).locator(".sfx-chain-row-name", { hasText: new RegExp(`^${label}$`) });
const outputRow = (page: Page) => studioShell(page).locator(".sfx-chain-output-row");
const viewName = (page: Page) => studioShell(page).locator(".sfx-view-module-name");
const selectedCard = (page: Page) => studioShell(page).locator(".sfx-module-card.selected");

/** Holds every render until the returned function is called; held requests then go on. */
async function holdRenders(page: Page): Promise<() => void> {
  let release = () => {};
  const held = new Promise<void>((resolve) => (release = resolve));
  await page.route("**/api/fx/render**", async (route) => {
    await held;
    await route.fallback();
  });
  return release;
}

test.describe("Studio chain", () => {
  test.beforeEach(async ({ app }) => {
    await openStudio(app);
  });

  test("P12 the chain starts empty; Add module inserts after the selected one and selects it", async ({
    app,
  }) => {
    await expect(rowNames(app)).toHaveCount(0);
    await expect(studioShell(app).getByText(/No modules yet/)).toBeVisible();
    await expect(outputRow(app)).toHaveAttribute("aria-current", "true");
    await addModule(app, "Gain");
    await addModule(app, "Fades");
    expect(await names(app)).toEqual(["Gain", "Fades"]);
    await rowName(app, "Gain").click();
    await addModule(app, "Reverse");
    expect(await names(app)).toEqual(["Gain", "Reverse", "Fades"]);
    await expect(selectedCard(app)).toHaveAttribute("aria-label", "Reverse");
    // Two of the same type are fine: each is its own module.
    await addModule(app, "Gain").catch(() => undefined);
    expect((await names(app)).filter((n) => n === "Gain")).toHaveLength(2);
  });

  test("P12 a new card scrolls into view; selecting a row scrolls its card back", async ({
    app,
  }) => {
    for (const l of ["EQ", "Clipper", "Gain", "Utility"]) await addModule(app, l);
    const cards = studioShell(app).locator(".sfx-chain-cards");
    await expect.poll(() => cards.evaluate((el) => el.scrollLeft)).toBeGreaterThan(0);
    await rowName(app, "EQ").click();
    await expect.poll(() => cards.evaluate((el) => el.scrollLeft)).toBe(0);
  });

  test("P15 the picker replaces the cards; the list and Output stay; Add module toggles it", async ({
    app,
  }) => {
    await addModule(app, "Gain");
    const add = studioShell(app).getByRole("button", { name: "Add module" });
    await add.click();
    const picker = modulePicker(app);
    await expect(picker).toBeVisible();
    await expect(picker.getByText("Adds after Gain")).toBeVisible();
    // The cards stay mounted, hidden.
    const card = studioShell(app).locator("[data-module-card]");
    await expect(card).toHaveCount(1);
    await expect(card).toBeHidden();
    await expect(studioShell(app).getByRole("region", { name: "Output" })).toBeVisible();
    await expect(rowName(app, "Gain")).toBeVisible();
    // Its bottom edge lines up with the Output strip (polled: the palette scales in).
    const bottom = async (l: typeof picker) => {
      const b = (await l.boundingBox())!;
      return b.y + b.height;
    };
    const output = studioShell(app).getByRole("region", { name: "Output" });
    await expect
      .poll(async () => Math.abs((await bottom(picker)) - (await bottom(output))))
      .toBeLessThanOrEqual(1);
    const headers = await picker.locator(".ds-cmd-header").allTextContents();
    expect(headers.length).toBeGreaterThan(1);
    await add.click();
    await expect(picker).toHaveCount(0);
    await expect(moduleCard(app, "Gain")).toBeVisible();
  });

  test("P15 mouse only: hover is the kit's grey and leaves nothing behind; a click adds", async ({
    app,
  }) => {
    await studioShell(app).getByRole("button", { name: "Add module" }).click();
    const picker = modulePicker(app);
    const gain = picker.getByRole("option", { name: "Gain", exact: true });
    const clipper = picker.getByRole("option", { name: "Clipper", exact: true });
    const bg = (l: typeof gain) => l.evaluate((el) => getComputedStyle(el).backgroundColor);
    const idle = await bg(clipper);
    // Nothing is highlighted until a key is used.
    await expect(picker.locator(".ds-cmd-item.active")).toHaveCount(0);
    await gain.hover();
    await expect.poll(() => bg(gain)).not.toBe(idle);
    await expect(gain).toHaveAttribute("aria-selected", "false");
    await expect(app.getByRole("tooltip")).toHaveCount(0);
    // Leaving the row puts it back exactly as it was.
    await app.mouse.move(0, 0);
    await expect.poll(() => bg(gain)).toBe(idle);
    await expect(picker.locator(".ds-cmd-item.active")).toHaveCount(0);
    await expect(app.getByRole("tooltip")).toHaveCount(0);
    await clipper.click();
    await expect(picker).toHaveCount(0);
    expect(await names(app)).toEqual(["Clipper"]);
    await expect(selectedCard(app)).toHaveAttribute("aria-label", "Clipper");
  });

  test("P15 the description is a Tip at the row's end, shown on hovering or focusing it", async ({
    app,
  }) => {
    await studioShell(app).getByRole("button", { name: "Add module" }).click();
    const picker = modulePicker(app);
    const row = picker.getByRole("option", { name: "Normalize", exact: true });
    const tip = row.locator(".ds-helptip");
    await row.hover();
    await app.waitForTimeout(150); // a bubble would be up by now
    await expect(app.getByRole("tooltip")).toHaveCount(0);
    await tip.hover();
    await expect(app.getByRole("tooltip")).toHaveText(
      "Scale so the highest peak, or the loudness, lands on a target level."
    );
    await app.mouse.move(0, 0);
    await expect(app.getByRole("tooltip")).toHaveCount(0);
    // A click on the help icon explains; it does not add.
    await tip.click();
    await expect(picker).toBeVisible();
    await expect(rowNames(app)).toHaveCount(0);
    // Keyboard focus shows it too.
    await tip.blur();
    await tip.focus();
    await expect(app.getByRole("tooltip")).toBeVisible();
    await tip.blur();
    await expect(app.getByRole("tooltip")).toHaveCount(0);
  });

  test("S24 keyboard only: typing highlights the first match, arrows move it, Enter adds", async ({
    app,
  }) => {
    const add = studioShell(app).getByRole("button", { name: "Add module" });
    await add.focus();
    await app.keyboard.press("Enter");
    const picker = modulePicker(app);
    const search = picker.getByRole("combobox", { name: "Search modules" });
    await expect(search).toBeFocused();
    await expect(picker.getByText("Adds at the end of the chain")).toBeVisible();
    const options = picker.getByRole("option");
    await expect(picker.locator(".ds-cmd-item.active")).toHaveCount(0);
    await app.keyboard.press("ArrowDown");
    await expect(options.first()).toHaveAttribute("aria-selected", "true");
    await app.keyboard.press("ArrowDown");
    await expect(options.nth(1)).toHaveAttribute("aria-selected", "true");
    await app.keyboard.press("ArrowUp");
    await app.keyboard.press("ArrowUp"); // wraps to the last
    await expect(options.last()).toHaveAttribute("aria-selected", "true");
    await expect(search).toBeFocused();
    // Space types: the Studio's play shortcut does not fire.
    await app.keyboard.press("Space");
    await expect(search).toHaveValue(" ");
    await expect(studioPlayButton(app)).not.toHaveClass(/playing/);
    await search.fill("");
    await app.keyboard.type("fad");
    await expect(options).toHaveCount(1);
    await expect(options.first()).toHaveText("Fades");
    await expect(options.first()).toHaveAttribute("aria-selected", "true");
    await expect(picker.locator(".ds-cmd-header")).toHaveText(["Shape"]);
    await search.fill("");
    await app.keyboard.press("ArrowDown");
    const second = options.nth(1);
    await expect(second).toHaveAttribute("aria-selected", "true");
    // A hover elsewhere does not move the keyboard highlight.
    await options.nth(3).hover();
    await expect(second).toHaveAttribute("aria-selected", "true");
    await expect(picker.locator(".ds-cmd-item.active")).toHaveCount(1);
    const label = (await second.getAttribute("aria-label"))!;
    await app.keyboard.press("Enter");
    await expect(picker).toHaveCount(0);
    expect(await names(app)).toEqual([label]);
    // Focus lands on the new module's row, so the list keys (S22) work at once.
    await expect(rowName(app, label)).toBeFocused();
  });

  test("S24 typing with no match shows an empty note; Enter adds nothing", async ({ app }) => {
    await studioShell(app).getByRole("button", { name: "Add module" }).click();
    const picker = modulePicker(app);
    await app.keyboard.type("zzz");
    await expect(picker.getByText("No module matches.")).toBeVisible();
    await app.keyboard.press("Enter");
    await expect(picker).toBeVisible();
    await expect(rowNames(app)).toHaveCount(0);
  });

  test("S24 Escape closes the picker wherever focus is", async ({ app }) => {
    await addModule(app, "Gain");
    const add = studioShell(app).getByRole("button", { name: "Add module" });
    const picker = modulePicker(app);
    // From the search box: focus goes back to Add module.
    await add.click();
    await app.keyboard.press("Escape");
    await expect(picker).toHaveCount(0);
    await expect(add).toBeFocused();
    await expect(moduleCard(app, "Gain")).toBeVisible();
    // After a click on blank space in the picker (below its shortest, first column).
    await add.click();
    const box = (await picker.boundingBox())!;
    await app.mouse.click(box.x + 40, box.y + box.height - 20);
    await expect(picker.getByRole("combobox")).not.toBeFocused();
    await app.keyboard.press("Escape");
    await expect(picker).toHaveCount(0);
    // After a click on blank space outside it (the page body).
    await add.click();
    await app.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    await app.keyboard.press("Escape");
    await expect(picker).toHaveCount(0);
    // From a module row: the first Escape closes the picker, the module stays selected.
    await add.click();
    await rowName(app, "Gain").focus();
    await app.keyboard.press("Escape");
    await expect(picker).toHaveCount(0);
    await expect(selectedCard(app)).toHaveAttribute("aria-label", "Gain");
    expect(await names(app)).toEqual(["Gain"]);
  });

  test("S24 Escape leaves dialogs, text fields and the other tab alone", async ({ app }) => {
    const add = studioShell(app).getByRole("button", { name: "Add module" });
    const picker = modulePicker(app);
    await add.click();
    // A text field's Escape reverts it (S21); the next Escape closes the picker.
    const field = trimStartField(app);
    await field.click();
    await field.fill("1.5");
    await app.keyboard.press("Escape");
    await expect(field).toHaveValue("0.000s");
    await expect(picker).toBeVisible();
    await app.keyboard.press("Escape");
    await expect(picker).toHaveCount(0);
    // A dialog above the Studio keeps its own Escape.
    await add.click();
    await app.keyboard.press("Control+s");
    const dialog = app.getByRole("dialog");
    await expect(dialog).toBeVisible();
    await app.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);
    await expect(picker).toBeVisible();
    // Also when focus fell to the page (a click on the dialog's chrome): D3.
    await app.keyboard.press("Control+s");
    await expect(dialog).toBeVisible();
    await app.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    await app.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);
    await expect(picker).toBeVisible();
    // With the Library showing, Escape is the Library's (it blurs its search box).
    await libraryTab(app).click();
    const search = app.getByLabel("Search sounds");
    await search.focus();
    await app.keyboard.press("Escape");
    await expect(search).not.toBeFocused();
    await studioTab(app).click();
    await expect(picker).toBeVisible();
  });

  test("S22 list keys: arrows select, Alt+arrows reorder, Delete removes, Escape selects Output", async ({
    app,
  }) => {
    for (const l of ["Gain", "Fades", "Reverse"]) await addModule(app, l);
    await rowName(app, "Gain").focus();
    await app.keyboard.press("ArrowDown");
    await expect(rowName(app, "Fades")).toBeFocused();
    await expect(selectedCard(app)).toHaveAttribute("aria-label", "Fades");
    // Up/Down are the list's, not a marker nudge or anything else.
    await expect(trimStartField(app)).toHaveValue("0.000s");

    await app.keyboard.press("Alt+ArrowUp");
    expect(await names(app)).toEqual(["Fades", "Gain", "Reverse"]);
    await expect(rowName(app, "Fades")).toBeFocused();
    await app.keyboard.press("Alt+ArrowDown");
    await app.keyboard.press("Alt+ArrowDown");
    expect(await names(app)).toEqual(["Gain", "Reverse", "Fades"]);

    await app.keyboard.press("Delete");
    expect(await names(app)).toEqual(["Gain", "Reverse"]);
    await expect(rowName(app, "Reverse")).toBeFocused(); // the neighbour takes focus

    await app.keyboard.press("ArrowDown"); // past the last module: the Output row
    await expect(outputRow(app)).toBeFocused();
    await expect(outputRow(app)).toHaveAttribute("aria-current", "true");
    await app.keyboard.press("ArrowUp");
    await expect(rowName(app, "Reverse")).toBeFocused();
    await app.keyboard.press("Escape");
    await expect(outputRow(app)).toHaveAttribute("aria-current", "true");
    await expect(selectedCard(app)).toHaveCount(0);
  });

  test("P12 dragging a row lands it at the end, from the last row's lower half, the space below and a gap", async ({
    app,
  }) => {
    for (const l of ["Gain", "Fades", "Reverse"]) await addModule(app, l);
    const grip = (label: string) => moduleRow(app, label);
    const list = app.getByRole("list", { name: "Modules" });
    const lastBox = async () => (await grip("Reverse").boundingBox())!;

    // Lower half of the last row.
    let b = await lastBox();
    await grip("Gain").dragTo(grip("Reverse"), { targetPosition: { x: b.width / 2, y: b.height - 2 } });
    expect(await names(app)).toEqual(["Fades", "Reverse", "Gain"]);

    // The empty space below the rows, where the hint shows "after the last".
    const l = (await list.boundingBox())!;
    b = (await grip("Gain").boundingBox())!;
    expect(l.y + l.height).toBeGreaterThan(b.y + b.height + 8); // there is room to drop into
    await grip("Fades").dragTo(list, { targetPosition: { x: l.width / 2, y: l.height - 2 } });
    expect(await names(app)).toEqual(["Reverse", "Gain", "Fades"]);

    // The gap between two rows.
    const top = (await grip("Reverse").boundingBox())!;
    const mid = (await grip("Gain").boundingBox())!;
    const gapY = (top.y + top.height + mid.y) / 2 - l.y;
    await grip("Fades").dragTo(list, { targetPosition: { x: l.width / 2, y: gapY } });
    expect(await names(app)).toEqual(["Reverse", "Fades", "Gain"]);

    // The first position still works.
    b = await lastBox();
    await grip("Gain").dragTo(grip("Reverse"), { targetPosition: { x: b.width / 2, y: 2 } });
    expect(await names(app)).toEqual(["Gain", "Reverse", "Fades"]);
  });

  test("P12 a module's switch in the list and on its card is one setting", async ({ app }) => {
    await addModule(app, "Gain");
    const inList = moduleRow(app, "Gain").getByRole("switch", { name: "Gain on" });
    const onCard = moduleCard(app, "Gain").getByRole("switch", { name: "Gain on" });
    await inList.click();
    await expect(onCard).toHaveAttribute("aria-checked", "false");
    await expect(moduleRow(app, "Gain")).toHaveClass(/bypassed/);
    await onCard.click();
    await expect(inList).toHaveAttribute("aria-checked", "true");
  });

  test("P12 the × on a card removes the module, like the list's; Ctrl+Z brings it back", async ({
    app,
  }) => {
    for (const l of ["Gain", "Fades"]) await addModule(app, l);
    await moduleCard(app, "Gain").getByRole("button", { name: "Remove Gain" }).click();
    expect(await names(app)).toEqual(["Fades"]);
    await expect(moduleCard(app, "Gain")).toHaveCount(0);
    await expect(selectedCard(app)).toHaveAttribute("aria-label", "Fades");
    await app.keyboard.press("Control+z");
    expect(await names(app)).toEqual(["Gain", "Fades"]);
  });

  test("P12 presets set a knob: Normalize offers common peak levels", async ({ app }) => {
    await addModule(app, "Normalize");
    const card = moduleCard(app, "Normalize");
    const presets = card.getByRole("group", { name: "Peak presets" });
    const levels = [0, -0.1, -0.3, -1, -3, -6];
    await expect(presets.getByRole("button")).toHaveCount(levels.length);
    for (const v of levels) {
      const name = `${v.toFixed(1)} dBFS`;
      await presets.getByRole("button", { name }).click();
      await expect(card.getByRole("slider", { name: "Peak" })).toHaveAttribute("aria-valuenow", String(v));
      await expect(presets.getByRole("button", { name })).toHaveAttribute("aria-pressed", "true");
    }
  });

  test("P12 cards collapse to a strip and expand again", async ({ app }) => {
    await addModule(app, "Fades");
    const card = moduleCard(app, "Fades");
    await card.getByRole("button", { name: "Collapse Fades" }).click();
    await expect(card).toHaveClass(/collapsed/);
    await expect(card.getByRole("slider")).toHaveCount(0);
    await card.getByRole("button", { name: "Expand Fades" }).click();
    await expect(card.getByRole("slider", { name: "Fade in" })).toBeVisible();
  });

  test("P12 an expanded card scrolls into view whole", async ({ app }) => {
    for (const l of ["EQ", "Gain", "Clipper", "Fades", "Utility", "Normalize"]) await addModule(app, l);
    const row = studioShell(app).locator(".sfx-chain-cards");
    const card = moduleCard(app, "Normalize");
    await card.getByRole("button", { name: "Collapse Normalize" }).click();
    await row.evaluate((e) => (e.scrollLeft = e.scrollWidth));
    await card.getByRole("button", { name: "Expand Normalize" }).click();
    await expect
      .poll(async () => {
        const [r, c] = [await row.boundingBox(), await card.boundingBox()];
        return Boolean(r && c && c.x >= r.x - 1 && c.x + c.width <= r.x + r.width + 1);
      })
      .toBe(true);
  });

  test("P12 the Pitch card: semitones and fine add up, shown as the total shift", async ({
    app,
  }) => {
    await addModule(app, "Pitch");
    const card = moduleCard(app, "Pitch");
    await expect(card).toContainText("No shift");
    await setKnob(app, "Pitch", "Semitones", "-5");
    await setKnob(app, "Pitch", "Fine", "25");
    await expect(card).toContainText("-4.75 st · ×0.760");
    // Pitch has no Mix, so no edge strip.
    await expect(card.locator(".sfx-mix-strip")).toHaveCount(0);
  });

  test("P12 drag a row to reorder the chain", async ({ app }) => {
    for (const l of ["Gain", "Fades", "Reverse"]) await addModule(app, l);
    await moduleRow(app, "Reverse").dragTo(moduleRow(app, "Gain"), {
      targetPosition: { x: 20, y: 2 },
    });
    expect(await names(app)).toEqual(["Reverse", "Gain", "Fades"]);
  });

  test("P12 a new EQ has only its Mid band on", async ({ app }) => {
    await addModule(app, "EQ");
    const card = moduleCard(app, "EQ");
    for (const [band, on] of [
      ["High-Pass", "false"],
      ["Low", "false"],
      ["Mid", "true"],
      ["High", "false"],
      ["Low-Pass", "false"],
    ]) {
      await expect(card.getByRole("switch", { name: `${band} band on` })).toHaveAttribute(
        "aria-checked",
        on
      );
    }
  });

  test("S23 Ctrl+Z undoes and Ctrl+Shift+Z / Ctrl+Y redo chain edits, trim included", async ({
    app,
  }) => {
    await addModule(app, "Gain");
    await setKnob(app, "Gain", "Gain", "6");
    await setTrimStart(app, 500);
    const knob = moduleCard(app, "Gain").getByRole("slider", { name: "Gain" });
    await expect(knob).toHaveAttribute("aria-valuenow", "6");

    expect(await keydownPrevented(app, { key: "z", code: "KeyZ", ctrlKey: true })).toBe(true);
    await expect(trimStartField(app)).toHaveValue("0.000s");
    await app.keyboard.press("Control+z");
    await expect(knob).toHaveAttribute("aria-valuenow", "0");
    await app.keyboard.press("Control+z");
    await expect(rowNames(app)).toHaveCount(0);

    await app.keyboard.press("Control+Shift+z");
    await expect(rowNames(app)).toHaveCount(1);
    await app.keyboard.press("Control+y");
    await expect(moduleCard(app, "Gain").getByRole("slider", { name: "Gain" })).toHaveAttribute(
      "aria-valuenow",
      "6"
    );
    await app.keyboard.press("Meta+y");
    await expect(trimStartField(app)).toHaveValue("0.500s");
  });

  test("S23 a burst of nudges is one undo step; a text field keeps its own Ctrl+Z", async ({
    app,
  }) => {
    await addModule(app, "Gain");
    const knob = moduleCard(app, "Gain").getByRole("slider", { name: "Gain" });
    await knob.focus();
    for (let i = 0; i < 4; i++) await app.keyboard.press("ArrowUp");
    await expect(knob).toHaveAttribute("aria-valuenow", "2");
    await app.keyboard.press("Control+z");
    await expect(knob).toHaveAttribute("aria-valuenow", "0");
    await expect(rowNames(app)).toHaveCount(1); // the add is its own step

    await moduleCard(app, "Gain").getByRole("button", { name: "Gain value, type to set" }).click();
    const field = moduleCard(app, "Gain").getByRole("textbox", { name: "Gain value" });
    await field.fill("3");
    expect(await keydownPrevented(app, { key: "z", code: "KeyZ", ctrlKey: true })).toBe(false);
    await expect(rowNames(app)).toHaveCount(1);
  });

  test("P12 the Output meter follows playback live; its peak box lights on clipping and holds until clicked", async ({ app }) => {
    const bar = studioShell(app).locator(".sfx-output-meter-rms").first();
    const height = async () => bar.evaluate((el) => parseFloat((el as HTMLElement).style.height) || 0);
    const clip = studioShell(app).locator(".sfx-output-peak");
    // The mocked sine peaks at -12.2 dBFS.
    await app.keyboard.press("Space");
    await expect(studioPlayButton(app)).toHaveClass(/playing/);
    await expect.poll(async () => height(), { timeout: 10_000 }).toBeGreaterThan(30); // the sine's RMS, about -15 dB, sits at 36%
    await expect(clip).not.toHaveClass(/\bclip\b/);

    await app.keyboard.press("Space"); // stop, then push the level over 0 dBFS
    await expect(studioPlayButton(app)).not.toHaveClass(/playing/);
    await addModule(app, "Gain");
    await setKnob(app, "Gain", "Gain", "18");
    await renderSettled(app);
    await studioPlayButton(app).click();
    await expect(studioPlayButton(app)).toHaveClass(/playing/);
    await expect(clip).toHaveClass(/\bclip\b/, { timeout: 10_000 });
    // The rendered output's own peak already lights the box before anything plays; stopping then
    // would leave no live peak to hold. Wait until the meter has reported one.
    await expect(clip).toHaveAttribute("title", /^Highest live peak/, { timeout: 10_000 });

    await app.keyboard.press("Space");
    await expect(studioPlayButton(app)).not.toHaveClass(/playing/);
    // The clip box holds until clicked, even once the level is back down.
    await setKnob(app, "Gain", "Gain", "0");
    await renderSettled(app);
    await expect(clip).toHaveClass(/\bclip\b/);
    await clip.click();
    await expect(clip).not.toHaveClass(/\bclip\b/);
    await expect.poll(async () => height(), { timeout: 5000 }).toBeLessThan(1);
  });

  test("P13 every control has a tooltip, drawn outside the card on hover or focus", async ({ app }) => {
    await addModule(app, "Utility");
    const tip = moduleCard(app, "Utility").getByRole("img", { name: /^Remove DC offset:/ });
    await tip.hover();
    const bubble = app.getByRole("tooltip");
    await expect(bubble).toContainText("Centers the waveform on zero");
    // In the page body, so the card's scrolling cannot clip it.
    expect(await bubble.evaluate((el) => el.parentElement === document.body)).toBe(true);
    await app.mouse.move(0, 0);
    await expect(bubble).toHaveCount(0);
    await addModule(app, "Gain");
    await expect(
      moduleCard(app, "Gain").getByRole("img", { name: /^Gain: Raises or lowers/ })
    ).toHaveCount(1);
  });

  test("P13 Normalize shows its applied gain and no edge strip", async ({ app }) => {
    await addModule(app, "Normalize");
    const card = moduleCard(app, "Normalize");
    // The mocked sine peaks at -12.2 dBFS; Normalize lifts it to -1.0.
    await expect(card).toContainText("Applied +11.2 dB");
    await expect(card.locator(".sfx-mix-strip")).toHaveCount(0);
  });

  test("P13 Normalize to loudness: the mode swaps the knob and its presets", async ({ app }) => {
    await addModule(app, "Normalize");
    const card = moduleCard(app, "Normalize");
    const mode = card.getByRole("group", { name: "Normalize to" });
    await expect(mode.getByRole("button", { name: "Peak" })).toHaveAttribute("aria-pressed", "true");
    await mode.getByRole("button", { name: "Loudness" }).click();
    await expect(mode.getByRole("button", { name: "Loudness" })).toHaveAttribute("aria-pressed", "true");
    await expect(card.getByRole("slider", { name: "Peak" })).toHaveCount(0);
    const knob = card.getByRole("slider", { name: "Loudness" });
    await expect(knob).toHaveAttribute("aria-valuenow", "-16");
    const presets = card.getByRole("group", { name: "Loudness presets" });
    await presets.getByRole("button", { name: "-23.0 LUFS" }).click();
    await expect(knob).toHaveAttribute("aria-valuenow", "-23");
    // The mocked sine is long enough to gate, so no short-sound note; the gain applied shows.
    await expect(card).toContainText(/Applied [+\u2212-]\d+\.\d dB/);
    await expect(card).not.toContainText("Under 0.4 s");
  });

  test("P13 the edge strip: Mix, Gain and the level change on processing modules only", async ({ app }) => {
    for (const l of ["Gain", "Fades", "Reverse", "Utility", "Clipper", "EQ"]) await addModule(app, l);
    for (const l of ["Gain", "Fades", "Reverse", "Utility"]) {
      await expect(moduleCard(app, l).locator(".sfx-mix-strip")).toHaveCount(0);
    }
    for (const l of ["Clipper", "EQ"]) {
      const strip = moduleCard(app, l).locator(".sfx-mix-strip");
      await expect(strip.getByRole("slider", { name: "Mix" })).toHaveCount(1);
      await expect(moduleCard(app, l).getByRole("slider", { name: "Mix" })).toHaveCount(1);
      await expect(strip.getByRole("slider", { name: "Gain" })).toHaveAttribute("aria-valuenow", "0");
      await expect(strip.getByRole("img", { name: /^Level change / })).toHaveCount(1);
    }
    await renderSettled(app);
    const clip = moduleCard(app, "Clipper");
    const level = clip.getByRole("img", { name: /^Level change / });
    await expect(level).toHaveText(/^\u2212\d+\.\d dB$/);
    // Hover shows the peaks; leaving hides them. Keyboard focus shows them; Escape hides them.
    await level.hover();
    const bubble = app.getByRole("tooltip");
    await expect(bubble).toContainText("Peak in -12.2 dBFS, out");
    await app.mouse.move(0, 0);
    await expect(bubble).toHaveCount(0);
    await level.focus();
    await expect(bubble).toContainText("Peak in -12.2 dBFS");
    await app.keyboard.press("Escape");
    await expect(bubble).toHaveCount(0);
    // Mix 0 is the dry sound: no level change. The card keeps its width as the number changes.
    const width = (await clip.boundingBox())!.width;
    await setKnob(app, "Clipper", "Mix", "0");
    await renderSettled(app);
    await expect(level).toHaveText("\u00b10.0 dB");
    expect((await clip.boundingBox())!.width).toBeCloseTo(width, 0);
    // The output gain comes after the Mix, so it moves the level even at Mix 0.
    await setKnob(app, "Clipper", "Gain", "6");
    await renderSettled(app);
    await expect(level).toHaveText("+6.0 dB");
    expect((await clip.boundingBox())!.width).toBeCloseTo(width, 0);
  });

  test("P13 Mix is a blend after the module: the Compressor's curve ignores it", async ({ app }) => {
    await addModule(app, "Compressor");
    const curve = moduleCard(app, "Compressor").locator(".sfx-graph-curve");
    const before = await curve.getAttribute("points");
    await setKnob(app, "Compressor", "Mix", "40");
    await expect(moduleCard(app, "Compressor").getByRole("slider", { name: "Mix" })).toHaveAttribute(
      "aria-valuenow",
      "40"
    );
    expect(await curve.getAttribute("points")).toBe(before);
  });

  test("P13 the Clipper draws its curve and gives its threshold", async ({ app }) => {
    await addModule(app, "Clipper");
    const card = moduleCard(app, "Clipper");
    await setKnob(app, "Clipper", "Peak reduction", "6");
    await expect(card.getByRole("img", { name: /threshold -6.0 dB under the peak/ })).toBeVisible();
    await expect(card).toContainText("Threshold -18.2 dBFS");
  });

  test("P13 Fades preview their curves and the envelope over the sound", async ({ app }) => {
    await addModule(app, "Fades");
    const card = moduleCard(app, "Fades");
    await expect(card.getByRole("group", { name: "Curve" }).getByRole("button")).toHaveText([
      "S-curve",
      "Fast attack",
      "Linear",
    ]);
    await expect(card.locator(".sfx-curve-icon")).toHaveCount(3);
    await expect(card.getByRole("img", { name: "Level over the sound with these fades" })).toBeVisible();
    await expect(card.locator(".sfx-fade-envelope figcaption")).toContainText("10.00 s");
  });

  test("P13 Utility on a mono sound says the stereo settings need two channels", async ({ app }) => {
    await addModule(app, "Utility");
    const card = moduleCard(app, "Utility");
    await expect(card).toContainText("Mono sound");
    await expect(card.getByRole("switch", { name: "Invert right" })).toBeDisabled();
    await expect(card.getByRole("switch", { name: "Invert left" })).toBeEnabled();
  });

  test("P14 selecting a module shows its output and its input behind it; Final output stays selected", async ({
    app,
  }) => {
    const wave = studioShell(app).locator(".sfx-editor-wave-canvas:visible");
    const pill = studioShell(app).locator(".sfx-view-pill");
    await addModule(app, "Gain");
    await setKnob(app, "Gain", "Gain", "6");
    await addModule(app, "Clipper"); // selected: the view shows it
    await setKnob(app, "Clipper", "Peak reduction", "6");
    await expect(viewName(app)).toHaveText("Clipper");
    await expect(pill.getByRole("button", { name: "Output", exact: true })).toHaveAttribute("aria-pressed", "true");
    await expect(wave).toHaveAttribute("data-ghost", "true");
    // The threshold at the Clipper's own scale: the sine after +6 dB peaks at -6.2 dBFS.
    await expect
      .poll(async () => Number(await wave.getAttribute("data-clip-level")))
      .toBeCloseTo(Math.pow(10, -12.2 / 20), 2);

    await rowName(app, "Gain").click();
    await expect(viewName(app)).toHaveText("Gain");
    await expect(pill.getByRole("button", { name: "Output", exact: true })).toHaveAttribute("aria-pressed", "true");
    await expect(wave).not.toHaveAttribute("data-clip-level", /.+/);

    // Final output: the waveform shows the chain's result, the module stays selected.
    const final = pill.getByRole("button", { name: "Final output" });
    await final.click();
    await expect(final).toHaveAttribute("aria-pressed", "true");
    await expect(wave).not.toHaveAttribute("data-ghost", /.+/);
    await expect(selectedCard(app)).toHaveAttribute("aria-label", "Gain");
    // Sticky: selecting another module keeps Final output.
    await rowName(app, "Clipper").click();
    await expect(final).toHaveAttribute("aria-pressed", "true");
    await expect(wave).not.toHaveAttribute("data-ghost", /.+/);
    await expect(wave).not.toHaveAttribute("data-clip-level", /.+/);
    await pill.getByRole("button", { name: "Output", exact: true }).click();
    await expect(wave).toHaveAttribute("data-ghost", "true");
  });

  test("P14 a bypassed module shows its input; Escape in the list goes back to Output", async ({
    app,
  }) => {
    const pill = studioShell(app).locator(".sfx-view-pill");
    await addModule(app, "Gain");
    await moduleRow(app, "Gain").getByRole("switch", { name: "Gain on" }).click();
    await expect(viewName(app)).toHaveText("Gain (bypassed)");
    await expect(pill.getByRole("button", { name: "Output", exact: true })).toHaveAttribute("aria-pressed", "true");
    await rowName(app, "Gain").focus();
    await app.keyboard.press("Escape");
    // Output selected: no module name, Output and Delta disabled, Final output on.
    await expect(viewName(app)).toHaveCount(0);
    await expect(pill.getByRole("button", { name: "Output", exact: true })).toBeDisabled();
    await expect(pill.getByRole("button", { name: "Final output" })).toHaveAttribute("aria-pressed", "true");
  });
});

test.describe("Studio chain bypass", () => {
  test.beforeEach(async ({ app }) => {
    await openStudio(app);
  });

  const bypass = (page: Page) =>
    studioShell(page).getByRole("switch", { name: "All modules on", exact: true });
  /** The modules' switches in the last render request the Studio sent. */
  const watchRenders = (page: Page) => {
    const sent: { enabled: boolean }[][] = [];
    page.on("request", (r) => {
      if (r.url().includes("/api/fx/render") && r.method() === "POST") {
        sent.push((r.postDataJSON() as { chain: { modules: { enabled: boolean }[] } }).chain.modules);
      }
    });
    return () => sent[sent.length - 1]?.map((m) => m.enabled);
  };

  test("P18 mouse: the chain's switch bypasses every module; each keeps its own switch", async ({
    app,
  }) => {
    const last = watchRenders(app);
    await expect(bypass(app)).toHaveCount(0); // nothing to bypass yet
    await addModule(app, "Gain");
    await setKnob(app, "Gain", "Gain", "6");
    await addModule(app, "Clipper");
    await moduleRow(app, "Gain").getByRole("switch", { name: "Gain on" }).click();
    await renderSettled(app);
    expect(last()).toEqual([false, true]);
    const editTab = studioShell(app).getByRole("tab", { name: "Edit" });
    await expect(editTab.locator(".sfx-module-dot")).toHaveCount(1);

    await bypass(app).click();
    await expect(bypass(app)).toHaveAttribute("aria-checked", "false");
    await expect(studioShell(app).locator(".sfx-chain")).toHaveClass(/chain-bypassed/);
    await renderSettled(app);
    expect(last()).toEqual([false, false]);
    // The module switches keep their own state; the module view says what plays.
    await expect(moduleRow(app, "Clipper").getByRole("switch", { name: "Clipper on" })).toHaveAttribute(
      "aria-checked",
      "true"
    );
    await expect(viewName(app)).toHaveText("Clipper (bypassed)");
    await expect(editTab.locator(".sfx-module-dot")).toHaveCount(0);

    // Back on: each module as it was.
    await bypass(app).click();
    await expect(bypass(app)).toHaveAttribute("aria-checked", "true");
    await renderSettled(app);
    expect(last()).toEqual([false, true]);

    // A module switched while the chain is bypassed keeps that for when it is back on.
    await bypass(app).click();
    await moduleRow(app, "Gain").getByRole("switch", { name: "Gain on" }).click();
    await renderSettled(app);
    expect(last()).toEqual([false, false]);
    await bypass(app).click();
    await renderSettled(app);
    expect(last()).toEqual([true, true]);

    // Removing every module hides the switch.
    for (const l of ["Gain", "Clipper"]) {
      await moduleRow(app, l).getByRole("button", { name: `Remove ${l}` }).click();
    }
    await expect(bypass(app)).toHaveCount(0);
  });

  test("P18 the bypass is an edit: undone with Ctrl+Z and named in the output dialog", async ({
    app,
  }) => {
    await addModule(app, "Gain");
    await setKnob(app, "Gain", "Gain", "6");
    await bypass(app).click();
    await app.keyboard.press("Control+s");
    const dlg = app.getByRole("dialog");
    await expect(dlg.locator(".sfx-included")).toContainText("All modules bypassed");
    await expect(dlg.locator(".sfx-included")).not.toContainText("Gain");
    await app.keyboard.press("Escape");
    await expect(dlg).toHaveCount(0);
    await app.keyboard.press("Control+z");
    await expect(bypass(app)).toHaveAttribute("aria-checked", "true");
    await app.keyboard.press("Control+Shift+z");
    await expect(bypass(app)).toHaveAttribute("aria-checked", "false");
  });

  test("S27 B toggles the chain's bypass from anywhere on the Edit tab, not in a text field", async ({
    app,
  }) => {
    const last = watchRenders(app);
    // No module: B does nothing and is not taken.
    expect(await keydownPrevented(app, { key: "b", code: "KeyB" })).toBe(false);
    await addModule(app, "Gain");
    await setKnob(app, "Gain", "Gain", "6");
    await renderSettled(app);
    await expect(app.locator(".sfx-statusbar:visible")).toContainText("Bypass chain");

    // A focused module row (keyboard-only use) keeps B working.
    await rowName(app, "Gain").focus();
    await app.keyboard.press("b");
    await expect(bypass(app)).toHaveAttribute("aria-checked", "false");
    await renderSettled(app);
    expect(last()).toEqual([false]);
    await expect(app.locator(".sfx-statusbar:visible")).toContainText("Chain on");

    // The switch itself by Tab and Space.
    await bypass(app).focus();
    await app.keyboard.press("Space");
    await expect(bypass(app)).toHaveAttribute("aria-checked", "true");

    // Typed into a text field, not a shortcut.
    await trimStartField(app).focus();
    await app.keyboard.press("b");
    await expect(bypass(app)).toHaveAttribute("aria-checked", "true");
    await app.keyboard.press("Escape");

    // Auto-repeat does nothing.
    await app.keyboard.down("b");
    await app.keyboard.down("b");
    await app.keyboard.up("b");
    await expect(bypass(app)).toHaveAttribute("aria-checked", "false");
    await app.keyboard.press("b");

    // On the Create tab the switch is not shown and B is not handled.
    await app.keyboard.press("c");
    expect(await keydownPrevented(app, { key: "b", code: "KeyB" })).toBe(false);
    await app.keyboard.press("c");
    await expect(bypass(app)).toHaveAttribute("aria-checked", "true");
  });
});

test.describe("Studio chain memory", () => {
  test.use({ apiOptions: { audioSeconds: 30 } });

  test("edits do not keep earlier renders' audio in memory", async ({ app }) => {
    await openStudio(app);
    const cdp = await app.context().newCDPSession(app);
    const audioBytes = async () => {
      await cdp.send("HeapProfiler.collectGarbage");
      const m = (await cdp.send("Runtime.getHeapUsage")) as { backingStorageSize?: number };
      return m.backingStorageSize ?? 0;
    };
    await setTrimStart(app, 1000);
    await addModule(app, "Gain");
    await setKnob(app, "Gain", "Gain", "6");
    await addModule(app, "Clipper"); // selected: the module view renders too
    await setKnob(app, "Clipper", "Peak reduction", "6");
    await renderSettled(app);
    const before = await audioBytes();
    test.skip(before === 0, "this Chromium does not report array buffer memory");
    for (const v of ["3", "4", "5", "7", "8", "9"]) {
      await setKnob(app, "Clipper", "Peak reduction", v);
      await renderSettled(app);
    }
    // Each render of this 30 s file is ~5 MB; keeping them grew by ~25 MB per edit.
    expect(await audioBytes()).toBeLessThan(before * 1.3);
  });
});

test.describe("Studio chain card sizes", () => {
  // A render per value: a short sound keeps each one quick, and card widths do not depend on it.
  test.use({ apiOptions: { audioSeconds: 1 } });
  test("P12 cards keep their width as values change, and values fit", async ({ app }) => {
    await app.setViewportSize({ width: 2400, height: 900 });
    await openStudio(app);
    const types = ["Gain", "Normalize", "Clipper", "Fades", "Utility"];
    for (const t of types) await addModule(app, t);
    await renderSettled(app);
    for (const t of types) {
      const card = moduleCard(app, t);
      const width = async () => Math.round((await card.boundingBox())?.width ?? 0);
      const first = await width();
      const knobs = card.getByRole("slider");
      for (let i = 0; i < (await knobs.count()); i++) {
        const k = knobs.nth(i);
        const name = (await k.getAttribute("aria-label")) ?? "";
        // One render per knob: the end of its range whose value is written longest.
        const ends = [await k.getAttribute("aria-valuemin"), await k.getAttribute("aria-valuemax")];
        const v = ends.map((e) => String(Number(e) - 0.123)).reduce((a, b) => (b.length > a.length ? b : a));
        await card.getByRole("button", { name: `${name} value, type to set` }).click();
        expect(await width(), `${t} while typing ${name}`).toBe(first);
        const input = card.getByRole("textbox", { name: `${name} value` });
        await input.fill(v);
        await input.press("Enter");
        await renderSettled(app);
        expect(await width(), `${t} ${name}`).toBe(first);
        const value = card.getByRole("button", { name: `${name} value, type to set` });
        expect(
          await value.evaluate((e) => e.scrollWidth <= e.clientWidth),
          `${t} ${name} value fits`
        ).toBe(true);
      }
    }
  });
});

test.describe("Compressor card", () => {
  test.use({ apiOptions: { audioPauses: true } });

  test("P13 Makeup shows only while Auto makeup is off, and the card keeps its width", async ({ app }) => {
    await openStudio(app);
    await addModule(app, "Compressor");
    const card = moduleCard(app, "Compressor");
    const knob = (name: string) => card.getByRole("button", { name: `${name} value, type to set` });
    await expect(knob("Threshold")).toBeVisible();
    await expect(knob("Ratio")).toContainText("4.0:1");
    const auto = card.getByRole("switch", { name: "Auto makeup" });
    await expect(auto).toHaveAttribute("aria-checked", "true");
    await expect(knob("Makeup")).toHaveCount(0);
    await expect(card.getByText(/^Makeup \+6\.\d dB$/)).toBeVisible();
    const width = (await card.boundingBox())?.width;
    await auto.click();
    await expect(knob("Makeup")).toBeVisible();
    expect((await card.boundingBox())?.width).toBe(width);
    await setKnob(app, "Compressor", "Makeup", "6");
    await expect(knob("Makeup")).toContainText("6.0 dB");
    await auto.click();
    await expect(knob("Makeup")).toHaveCount(0);
  });

  test("P13 the curve follows the knobs at once; the reduction comes with the render", async ({ app }) => {
    await openStudio(app);
    await addModule(app, "Compressor");
    const card = moduleCard(app, "Compressor");
    const meter = card.getByRole("meter", { name: "Gain reduction" });
    // The test tone peaks at -12.3 dBFS: over the default -18 dB threshold.
    await expect(meter).toHaveAttribute("aria-valuetext", /^-\d+\.\d dB at most$/);
    const before = Number(await meter.getAttribute("aria-valuenow"));
    expect(before).toBeGreaterThan(1);
    // Hold every render: the curve must not wait for one, the measured reduction does.
    const release = await holdRenders(app);
    const curve = card.locator(".sfx-dyn-curve polyline");
    const curveBefore = await curve.getAttribute("points");
    await setKnob(app, "Compressor", "Threshold", "-36");
    await expect(curve).not.toHaveAttribute("points", curveBefore ?? "");
    expect(Number(await meter.getAttribute("aria-valuenow"))).toBe(before);
    release();
    await expect.poll(async () => Number(await meter.getAttribute("aria-valuenow"))).toBeGreaterThan(before + 3);
    // The meter shows the compressor alone: the Mix after it does not change what it takes off.
    const reduction = await meter.getAttribute("aria-valuetext");
    await setKnob(app, "Compressor", "Mix", "0");
    await expect(meter).toHaveAttribute("aria-valuetext", reduction ?? "");
    await setKnob(app, "Compressor", "Threshold", "0");
    await expect(meter).toHaveAttribute("aria-valuetext", "0.0 dB at most");
  });

  test("P13 behind another module and not selected, the card does not guess its input", async ({ app }) => {
    await openStudio(app);
    await addModule(app, "Gain");
    await addModule(app, "Compressor");
    const card = moduleCard(app, "Compressor");
    const meter = card.getByRole("meter", { name: "Gain reduction" });
    // Selected: it measures its real input (the Gain's output).
    await expect(meter).toHaveAttribute("aria-valuetext", /dB at most$/);
    await moduleRow(app, "Gain").getByRole("button", { name: "Gain", exact: true }).click();
    // Its input is not known here: the hint takes the meter's place.
    await expect(card.getByText("Select this module to measure its input.")).toBeVisible();
    await expect(meter).toHaveCount(0);
    await moduleRow(app, "Compressor").getByRole("button", { name: "Compressor", exact: true }).click();
    await expect(meter).toHaveAttribute("aria-valuetext", /dB at most$/);
  });

  test("P19 Presets set every knob, name the match until a knob moves, and undo in one step", async ({
    app,
  }) => {
    await openStudio(app);
    await addModule(app, "Gain");
    // A module with too few controls to need presets has no menu.
    await expect(moduleCard(app, "Gain").getByRole("button", { name: "Presets" })).toHaveCount(0);
    await addModule(app, "Compressor");
    const card = moduleCard(app, "Compressor");
    const knob = (name: string) => card.getByRole("button", { name: `${name} value, type to set` });
    const trigger = card.getByRole("button", { name: /^Presets/ });
    await expect(trigger).toHaveText("Presets");

    // Mouse: pick from the menu.
    await trigger.click();
    const menu = card.getByRole("menu", { name: "Compressor presets" });
    await expect(menu.getByRole("menuitem")).toHaveText([
      "Vocal smooth",
      "Vocal fast",
      "Punch",
      "Sustain",
      "Pumping",
      "Parallel",
    ]);
    await menu.getByRole("menuitem", { name: "Vocal fast" }).click();
    await expect(menu).toHaveCount(0);
    await expect(trigger).toHaveText("Vocal fast");
    await expect(trigger).toHaveAccessibleName("Presets: Vocal fast");
    await expect(knob("Attack")).toContainText("1.0 ms");
    await expect(knob("Ratio")).toContainText("4.0:1");
    await expect(card.getByRole("group", { name: "Detection" }).getByRole("button", { name: "Peak" })).toHaveAttribute(
      "aria-pressed",
      "true"
    );

    // A second pick replaces everything, including a setting the first one set.
    await trigger.click();
    await expect(menu.getByRole("menuitem", { name: "Vocal fast" })).toBeFocused(); // opens on the current one
    await menu.getByRole("menuitem", { name: "Parallel" }).click();
    await expect(knob("Mix")).toContainText("40");
    await setKnob(app, "Compressor", "Ratio", "8");
    await expect(trigger).toHaveText("Presets");

    // Undo: the knob, then the whole preset at once, then the first preset.
    await trigger.focus();
    await app.keyboard.press("Control+z");
    await expect(trigger).toHaveText("Parallel");
    await app.keyboard.press("Control+z");
    await expect(trigger).toHaveText("Vocal fast");
    await expect(knob("Mix")).toContainText("100");
    await app.keyboard.press("Control+z");
    await expect(trigger).toHaveText("Presets");
    await expect(knob("Attack")).toContainText("10.0 ms");

    // Keyboard: Escape closes only the menu; a pick returns focus to the trigger.
    await app.keyboard.press("Enter");
    await expect(menu.getByRole("menuitem").first()).toBeFocused();
    await app.keyboard.press("Escape");
    await expect(menu).toHaveCount(0);
    await expect(trigger).toBeFocused();
    await expect(moduleCard(app, "Compressor")).toBeVisible();
    await app.keyboard.press("Enter");
    await app.keyboard.press("End");
    await app.keyboard.press("Enter");
    await expect(trigger).toHaveText("Parallel");
    await expect(trigger).toBeFocused();
  });

  test("P19 on a short window the Presets menu is whole and stays by its trigger", async ({ app }) => {
    await app.setViewportSize({ width: 1024, height: 560 });
    await openStudio(app);
    await addModule(app, "Compressor");
    const card = moduleCard(app, "Compressor");
    const trigger = card.getByRole("button", { name: /^Presets/ });
    await trigger.click();
    const menu = card.getByRole("menu", { name: "Compressor presets" });
    const t = (await trigger.boundingBox())!;
    // The menu's opening transition scales it: measure once it has settled.
    await expect
      .poll(async () => {
        const b = (await menu.boundingBox())!;
        return Math.abs(b.x + b.width - (t.x + t.width));
      })
      .toBeLessThan(2);
    const m = (await menu.boundingBox())!;
    expect(m.y).toBeGreaterThanOrEqual(0);
    expect(m.y + m.height).toBeLessThanOrEqual(560);
    // A scroll that leaves the trigger where it is (one under way as the menu opened reports
    // late) does not close the menu.
    await app.evaluate(
      () =>
        new Promise((done) => {
          document.dispatchEvent(new Event("scroll"));
          requestAnimationFrame(() => requestAnimationFrame(done));
        })
    );
    await expect(menu).toBeVisible();
    // Every item can be clicked: none is hidden under the card row's edge.
    await menu.getByRole("menuitem", { name: "Parallel" }).click();
    await expect(trigger).toHaveText("Parallel");
    // A press on the menu's own padding keeps it open and Escape with it.
    await trigger.click();
    await menu.click({ position: { x: 2, y: 2 } });
    await app.keyboard.press("Escape");
    await expect(menu).toHaveCount(0);
    await expect(trigger).toBeFocused();
  });

  test("P19 every module with presets offers them; the Gate and De-esser menus set their knobs", async ({
    app,
  }) => {
    await openStudio(app);
    await addModule(app, "Gate");
    const gate = moduleCard(app, "Gate");
    await gate.getByRole("button", { name: /^Presets/ }).click();
    await gate.getByRole("menuitem", { name: "Hard gate" }).click();
    await expect(gate.getByRole("button", { name: "Range value, type to set" })).toContainText("80");
    await addModule(app, "De-esser");
    const deess = moduleCard(app, "De-esser");
    await deess.getByRole("button", { name: /^Presets/ }).click();
    await deess.getByRole("menuitem", { name: "Lower voice" }).click();
    await expect(deess.getByRole("button", { name: /^Presets/ })).toHaveText("Lower voice");
    await expect(deess.getByRole("button", { name: "Frequency value, type to set" })).toContainText("4");
    // A preset never switches the module on or off.
    await deess.getByRole("switch", { name: "De-esser on" }).click();
    await deess.getByRole("button", { name: /^Presets/ }).click();
    await deess.getByRole("menuitem", { name: "Strong" }).click();
    await expect(deess.getByRole("switch", { name: "De-esser on" })).toHaveAttribute("aria-checked", "false");
  });

  test("P14 a failed measurement leaves the meter empty but still shows the module", async ({ app }) => {
    await app.route("**/api/fx/trace", (route) =>
      route.fulfill({ status: 500, contentType: "application/json", body: '{"detail":"boom"}' })
    );
    await openStudio(app);
    await addModule(app, "Compressor");
    await expect(viewName(app)).toHaveText("Compressor");
    await expect(app.getByText(/Gain reduction measurement failed/)).toBeVisible();
    const meter = moduleCard(app, "Compressor").getByRole("meter", { name: "Gain reduction" });
    await expect(meter).toHaveAttribute("aria-valuetext", "not measured");
    const wave = studioShell(app).locator("canvas.sfx-editor-wave-canvas").first();
    await expect(wave).not.toHaveAttribute("data-reduction", "true");
  });

  test("P14 a viewed Compressor draws its gain reduction over the waveform", async ({ app }) => {
    await openStudio(app);
    await addModule(app, "Compressor");
    const wave = studioShell(app).locator("canvas.sfx-editor-wave-canvas").first();
    await expect(wave).toHaveAttribute("data-reduction", "true");
    await moduleRow(app, "Compressor").getByRole("switch", { name: "Compressor on" }).click();
    await expect(wave).not.toHaveAttribute("data-reduction", "true");
  });
});

test.describe("Limiter card", () => {
  test.use({ apiOptions: { audioPauses: true } });

  test("P13 the curve follows the knobs at once; the reduction comes with the render", async ({ app }) => {
    await openStudio(app);
    await addModule(app, "Limiter");
    const card = moduleCard(app, "Limiter");
    const knob = (name: string) => card.getByRole("button", { name: `${name} value, type to set` });
    for (const name of ["Drive", "Ceiling", "Attack", "Release"]) {
      await expect(knob(name)).toBeVisible();
    }
    await expect(card.getByRole("slider", { name: "Mix" })).toBeVisible();
    const meter = card.getByRole("meter", { name: "Gain reduction" });
    // The test tone peaks well under the default -1 dB ceiling: nothing to limit.
    await expect(meter).toHaveAttribute("aria-valuetext", "0.0 dB at most");
    // Hold every render: the curve must not wait for one, the measured reduction does.
    const release = await holdRenders(app);
    const curve = card.locator(".sfx-dyn-curve polyline");
    const curveBefore = await curve.getAttribute("points");
    await setKnob(app, "Limiter", "Ceiling", "-18");
    await expect(curve).not.toHaveAttribute("points", curveBefore ?? "");
    await expect(meter).toHaveAttribute("aria-valuetext", "0.0 dB at most");
    release();
    await expect.poll(async () => Number(await meter.getAttribute("aria-valuenow"))).toBeGreaterThan(3);
    // Drive pushes more of it into the ceiling; the drive itself is no reduction.
    const before = Number(await meter.getAttribute("aria-valuenow"));
    await setKnob(app, "Limiter", "Drive", "6");
    await expect.poll(async () => Number(await meter.getAttribute("aria-valuenow"))).toBeCloseTo(before + 6, 0);
    await setKnob(app, "Limiter", "Ceiling", "0");
    await setKnob(app, "Limiter", "Drive", "0");
    await expect(meter).toHaveAttribute("aria-valuetext", "0.0 dB at most");
  });

  test("P13 behind another module and not selected, the card does not guess its input", async ({ app }) => {
    await openStudio(app);
    await addModule(app, "Gain");
    await addModule(app, "Limiter");
    const card = moduleCard(app, "Limiter");
    const meter = card.getByRole("meter", { name: "Gain reduction" });
    await expect(meter).toHaveAttribute("aria-valuetext", /dB at most$/);
    await moduleRow(app, "Gain").getByRole("button", { name: "Gain", exact: true }).click();
    await expect(card.getByText("Select this module to measure its input.")).toBeVisible();
    await expect(meter).toHaveCount(0);
    await moduleRow(app, "Limiter").getByRole("button", { name: "Limiter", exact: true }).click();
    await expect(meter).toHaveAttribute("aria-valuetext", /dB at most$/);
  });

  test("P14 a viewed Limiter draws its gain reduction over the waveform", async ({ app }) => {
    await openStudio(app);
    await addModule(app, "Limiter");
    const wave = studioShell(app).locator("canvas.sfx-editor-wave-canvas").first();
    await expect(wave).toHaveAttribute("data-reduction", "true");
    await moduleRow(app, "Limiter").getByRole("switch", { name: "Limiter on" }).click();
    await expect(wave).not.toHaveAttribute("data-reduction", "true");
  });

  test("P14 a viewed Limiter draws its ceiling on the waveform, following the knob at once", async ({ app }) => {
    await openStudio(app);
    await addModule(app, "Limiter");
    const wave = studioShell(app).locator("canvas.sfx-editor-wave-canvas").first();
    const level = async () => Number(await wave.getAttribute("data-clip-level"));
    await expect.poll(level).toBeCloseTo(10 ** (-1 / 20), 4); // the default -1 dB
    const release = await holdRenders(app);
    await setKnob(app, "Limiter", "Ceiling", "-6");
    await expect.poll(level).toBeCloseTo(10 ** (-6 / 20), 4);
    release();
    await moduleRow(app, "Limiter").getByRole("switch", { name: "Limiter on" }).click();
    await expect(wave).not.toHaveAttribute("data-clip-level", /.+/);
  });

  test("P19 its Presets set every knob", async ({ app }) => {
    await openStudio(app);
    await addModule(app, "Limiter");
    const card = moduleCard(app, "Limiter");
    await card.getByRole("button", { name: /^Presets/ }).click();
    await card.getByRole("menuitem", { name: "Loudest" }).click();
    await expect(card.getByRole("button", { name: "Drive value, type to set" })).toContainText("12.0");
    await expect(card.getByRole("button", { name: /^Presets/ })).toContainText("Loudest");
  });
});

test("P15 a category with no modules drops out of the picker", async ({ app }) => {
  // The real registry without its Cleanup modules (routes added later take precedence).
  const registry = JSON.parse(readFileSync(new URL("./fxModules.json", import.meta.url), "utf-8")) as {
    modules: { category: string }[];
  };
  const trimmed = { ...registry, modules: registry.modules.filter((m) => m.category !== "Cleanup") };
  await app.route("**/api/fx/modules", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(trimmed) })
  );
  await openStudio(app);
  await studioShell(app).getByRole("button", { name: "Add module" }).click();
  const headers = await modulePicker(app).locator(".ds-cmd-header").allTextContents();
  expect(headers.length).toBeGreaterThan(1);
  expect(headers).not.toContain("Cleanup");
});

test.describe("Gate card", () => {
  test.use({ apiOptions: { audioPauses: true } });

  test("P13 the curve follows the knobs at once; the reduction comes with the render", async ({ app }) => {
    await openStudio(app);
    await addModule(app, "Gate");
    const card = moduleCard(app, "Gate");
    const knob = (name: string) => card.getByRole("button", { name: `${name} value, type to set` });
    for (const name of ["Threshold", "Ratio", "Knee", "Range", "Attack", "Release"]) {
      await expect(knob(name)).toBeVisible();
    }
    const meter = card.getByRole("meter", { name: "Gain reduction" });
    // The pauses in the test sound fall under the threshold: the gate closes them by its range.
    await expect(meter).toHaveAttribute("aria-valuetext", "-40.0 dB at most");
    // Hold every render: the curve must not wait for one, the measured reduction does.
    const release = await holdRenders(app);
    const curve = card.locator(".sfx-dyn-curve polyline");
    const curveBefore = await curve.getAttribute("points");
    await setKnob(app, "Gate", "Threshold", "-20");
    await expect(curve).not.toHaveAttribute("points", curveBefore ?? "");
    await setKnob(app, "Gate", "Range", "20");
    await expect(meter).toHaveAttribute("aria-valuetext", "-40.0 dB at most");
    release();
    await expect(meter).toHaveAttribute("aria-valuetext", "-20.0 dB at most");
    await setKnob(app, "Gate", "Ratio", "1");
    await expect(meter).toHaveAttribute("aria-valuetext", "0.0 dB at most");
  });

  test("P13 behind another module and not selected, the card does not guess its input", async ({ app }) => {
    await openStudio(app);
    await addModule(app, "Gain");
    await addModule(app, "Gate");
    const card = moduleCard(app, "Gate");
    const meter = card.getByRole("meter", { name: "Gain reduction" });
    await expect(meter).toHaveAttribute("aria-valuetext", /dB at most$/);
    await moduleRow(app, "Gain").getByRole("button", { name: "Gain", exact: true }).click();
    // Its input is not known here: the hint takes the meter's place.
    await expect(card.getByText("Select this module to measure its input.")).toBeVisible();
    await expect(meter).toHaveCount(0);
    await moduleRow(app, "Gate").getByRole("button", { name: "Gate", exact: true }).click();
    await expect(meter).toHaveAttribute("aria-valuetext", /dB at most$/);
  });

  test("P14 a viewed Gate draws its gain reduction over the waveform", async ({ app }) => {
    await openStudio(app);
    await addModule(app, "Gate");
    const wave = studioShell(app).locator("canvas.sfx-editor-wave-canvas").first();
    await expect(wave).toHaveAttribute("data-reduction", "true");
    await moduleRow(app, "Gate").getByRole("switch", { name: "Gate on" }).click();
    await expect(wave).not.toHaveAttribute("data-reduction", "true");
  });

  test("P14 a viewed Gate draws its threshold on the waveform, following the knob at once", async ({ app }) => {
    await openStudio(app);
    await addModule(app, "Gate");
    const wave = studioShell(app).locator("canvas.sfx-editor-wave-canvas").first();
    const level = async () => Number(await wave.getAttribute("data-clip-level"));
    await expect.poll(level).toBeCloseTo(10 ** (-40 / 20), 5); // the default -40 dB
    const release = await holdRenders(app);
    await setKnob(app, "Gate", "Threshold", "-12");
    await expect.poll(level).toBeCloseTo(10 ** (-12 / 20), 5);
    release();
    await moduleRow(app, "Gate").getByRole("switch", { name: "Gate on" }).click();
    await expect(wave).not.toHaveAttribute("data-clip-level", /.+/);
  });
});

test.describe("De-esser card", () => {
  // A steady 7 kHz tone at -12 dBFS: something for the de-esser to catch.
  test.use({ apiOptions: { audioFreqHz: 7000 } });

  test("P13 its controls speak Hz, % and dB", async ({ app }) => {
    await openStudio(app);
    await addModule(app, "De-esser");
    const card = moduleCard(app, "De-esser");
    const knob = (name: string) => card.getByRole("button", { name: `${name} value, type to set` });
    await expect(knob("Frequency")).toContainText("3.00 kHz");
    await expect(knob("Intensity")).toContainText("50 %");
    await expect(knob("Max reduction")).toContainText("12.0 dB");
  });

  test("P13 the split follows the knobs at once; the reduction comes with the render", async ({ app }) => {
    await openStudio(app);
    await addModule(app, "De-esser");
    const card = moduleCard(app, "De-esser");
    const meter = card.getByRole("meter", { name: "Gain reduction" });
    await expect(meter).toHaveAttribute("aria-valuetext", /^-\d+\.\d dB at most$/);
    const before = Number(await meter.getAttribute("aria-valuenow"));
    expect(before).toBeGreaterThan(0.5);
    // Hold every render: the split must not wait for one, the measured reduction does.
    const release = await holdRenders(app);
    const split = card.locator(".sfx-deess-graph .sfx-graph-threshold");
    const x = await split.getAttribute("x1");
    await setKnob(app, "De-esser", "Frequency", "1000");
    await expect(split).not.toHaveAttribute("x1", x ?? "");
    await setKnob(app, "De-esser", "Intensity", "90");
    expect(Number(await meter.getAttribute("aria-valuenow"))).toBe(before);
    release();
    await expect.poll(async () => Number(await meter.getAttribute("aria-valuenow"))).toBeGreaterThan(before + 1);
    // The mock's trace: max reduction x intensity.
    await setKnob(app, "De-esser", "Max reduction", "3");
    await expect(meter).toHaveAttribute("aria-valuetext", "-2.7 dB at most");
    await setKnob(app, "De-esser", "Intensity", "0");
    await expect(meter).toHaveAttribute("aria-valuetext", "0.0 dB at most");
  });

  test("P14 a viewed De-esser draws its reduction over the waveform", async ({ app }) => {
    await openStudio(app);
    await addModule(app, "De-esser");
    const wave = studioShell(app).locator("canvas.sfx-editor-wave-canvas").first();
    await expect(wave).toHaveAttribute("data-reduction", "true");
    await moduleRow(app, "De-esser").getByRole("switch", { name: "De-esser on" }).click();
    await expect(wave).not.toHaveAttribute("data-reduction", "true");
  });
});

test.describe("Studio errors", () => {
  test("a failed render shows as a toast (what failed, why) that the close button dismisses", async ({
    app,
  }) => {
    await openStudio(app);
    await app.route("**/api/fx/render**", (r) =>
      r.fulfill({
        status: 500,
        contentType: "application/json",
        body: JSON.stringify({ detail: "Array buffer allocation failed" }),
      })
    );
    await addModule(app, "Gain");
    await setKnob(app, "Gain", "Gain", "3");
    const toast = app.getByRole("alert").filter({ hasText: "Render failed" });
    await expect(toast.locator(".ds-toast-title")).toHaveText("Render failed");
    await expect(toast.locator(".ds-toast-msg")).toHaveText("Array buffer allocation failed");
    // Not repeated in the status line; no hints for keys that are gone.
    await expect(app.locator(".sfx-statusbar:visible")).not.toContainText("Render failed");
    await expect(app.locator(".sfx-statusbar:visible")).not.toContainText("Loop / Variations / Split");
    // The knob's render is deferred until its value settles; dismiss after it failed too.
    await renderSettled(app);
    await toast.getByRole("button", { name: "Dismiss error" }).click();
    await expect(toast).toHaveCount(0);
  });
});

test("Save to Library is disabled until the sound is edited", async ({ app }) => {
  await openStudio(app);
  const save = app.getByRole("button", { name: "Save to Library" });
  await expect(save).toBeDisabled();
  await expect(app.getByRole("button", { name: "Download", exact: true })).toBeEnabled();
  await addModule(app, "Gain");
  await expect(save).toBeEnabled();
});

test.describe("Output channels (ADR 0039)", () => {
  const channelSwitch = (page: Page) => studioShell(page).getByRole("button", { name: "Output channels" });

  test("P12 a mono sound has nothing to fold: the switch shows M, disabled", async ({ app }) => {
    await openStudio(app);
    await expect(channelSwitch(app)).toBeDisabled();
    await expect(channelSwitch(app)).toHaveText("M");
  });

  test.describe("a stereo sound", () => {
    test.use({ apiOptions: { audioChannels: 2 } });

    test("P12 the switch folds the output to mono, warns when it cancels, and is undone", async ({
      app,
    }) => {
      const chains: unknown[] = [];
      app.on("request", (r) => {
        if (r.url().includes("/api/fx/render")) {
          chains.push((JSON.parse(r.postData() ?? "{}") as { chain: unknown }).chain);
        }
      });
      await openStudio(app);
      const sw = channelSwitch(app);
      await expect(sw).toBeEnabled();
      await expect(sw).toHaveText("St");
      // Keyboard: open, pick the mix, Enter.
      await sw.focus();
      await app.keyboard.press("Enter");
      await app.keyboard.press("ArrowDown");
      await app.keyboard.press("Enter");
      await expect(sw).toHaveText("M");
      await renderSettled(app);
      expect(chains.at(-1)).toMatchObject({ mono: "mix" });
      // The same tone on both sides: nothing cancels.
      const output = studioShell(app).getByRole("region", { name: "Output" });
      await expect(output.getByRole("status")).toBeEmpty();

      // One side inverted: the mix cancels, and the switch says so.
      await addModule(app, "Utility");
      await moduleCard(app, "Utility").getByRole("switch", { name: "Invert left" }).click();
      await renderSettled(app);
      await expect(output.getByRole("status")).toHaveText("Cancels");
      // Escape closes an open list without changing the pick.
      await sw.click();
      await app.keyboard.press("Escape");
      await expect(app.getByRole("listbox")).toHaveCount(0);
      await expect(sw).toHaveText("M");
      // One channel kept whole: no warning.
      await sw.click();
      await app.getByRole("option", { name: /^Left/ }).click();
      await renderSettled(app);
      await expect(output.getByRole("status")).toBeEmpty();
      expect(chains.at(-1)).toMatchObject({ mono: "left" });

      await downloadButton(app).click();
      await expect(app.getByRole("dialog", { name: "Download" })).toContainText("Mono output (left channel)");
      await app.keyboard.press("Escape");

      // Ctrl+Z steps back through the switch (S23).
      await studioShell(app).locator(".sfx-chain-output-row").click();
      await app.keyboard.press("Control+z"); // the left pick
      await app.keyboard.press("Control+z"); // the inverted side
      await app.keyboard.press("Control+z"); // the Utility module
      await app.keyboard.press("Control+z"); // the mix
      await expect(sw).toHaveText("St");
    });
  });
});

test("P12 the Transient shaper's card: four knobs, a Mix, and presets that set them", async ({ app }) => {
  await openStudio(app);
  await addModule(app, "Transient shaper");
  const card = moduleCard(app, "Transient shaper");
  for (const knob of ["Attack", "Sustain", "Attack time", "Sustain time", "Mix"]) {
    await expect(card.getByRole("slider", { name: knob, exact: true })).toBeVisible();
  }
  await card.getByRole("button", { name: /Presets/ }).click();
  await app.getByRole("menuitem", { name: "Tighten tail" }).click();
  await expect(card.getByRole("slider", { name: "Sustain", exact: true })).toHaveAttribute("aria-valuenow", "-9");
  await expect(card.getByRole("slider", { name: "Attack", exact: true })).toHaveAttribute("aria-valuenow", "0");
});

test("P12 the Saturation's card: Tape's controls stay in view, disabled until Tape is picked", async ({ app }) => {
  await openStudio(app);
  await addModule(app, "Saturation");
  const card = moduleCard(app, "Saturation");
  const lift = card.getByRole("slider", { name: "Low lift", exact: true });
  const rollOff = card.getByRole("slider", { name: "High roll-off", exact: true });
  for (const knob of ["Drive", "Tone", "Output", "Mix"]) {
    await expect(card.getByRole("slider", { name: knob, exact: true })).toBeVisible();
  }
  await expect(lift).toHaveAttribute("aria-disabled", "true");
  await expect(rollOff).toHaveAttribute("aria-disabled", "true");
  await card.getByRole("button", { name: "Tape", exact: true }).click();
  await expect(lift).not.toHaveAttribute("aria-disabled", "true");
  await expect(rollOff).not.toHaveAttribute("aria-disabled", "true");
  // The keyboard reaches an enabled knob and moves it.
  await lift.focus();
  await app.keyboard.press("ArrowUp");
  await expect(lift).toHaveAttribute("aria-valuenow", "2.5");
  await card.getByRole("button", { name: /Presets/ }).click();
  await app.getByRole("menuitem", { name: "Crunch" }).click();
  await expect(card.getByRole("button", { name: "Hard", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(lift).toHaveAttribute("aria-disabled", "true");
});

test("P12 the Bitcrusher's card: Bits and Rate knobs, a Mix, and presets that set them", async ({ app }) => {
  await openStudio(app);
  await addModule(app, "Bitcrusher");
  const card = moduleCard(app, "Bitcrusher");
  for (const knob of ["Bits", "Rate", "Mix"]) {
    await expect(card.getByRole("slider", { name: knob, exact: true })).toBeVisible();
  }
  await card.getByRole("button", { name: /Presets/ }).click();
  await app.getByRole("menuitem", { name: "Crushed" }).click();
  await expect(card.getByRole("slider", { name: "Bits", exact: true })).toHaveAttribute("aria-valuenow", "4");
  await expect(card.getByRole("slider", { name: "Rate", exact: true })).toHaveAttribute("aria-valuenow", "48000");
});

test("P12 the De-noise card: Floor stays in view, disabled while Auto floor sets it", async ({ app }) => {
  await openStudio(app);
  await addModule(app, "De-noise");
  const card = moduleCard(app, "De-noise");
  const floor = card.getByRole("slider", { name: "Floor", exact: true });
  await expect(card.getByRole("slider", { name: "Reduction", exact: true })).toBeVisible();
  await expect(floor).toHaveAttribute("aria-disabled", "true");
  const auto = card.getByRole("switch", { name: "Auto floor" });
  await expect(auto).toHaveAttribute("aria-checked", "true");
  await auto.click();
  await expect(auto).toHaveAttribute("aria-checked", "false");
  await expect(floor).not.toHaveAttribute("aria-disabled", "true");
  await floor.focus();
  await app.keyboard.press("ArrowUp");
  await expect(floor).toHaveAttribute("aria-valuenow", "-49.5");
  await card.getByRole("button", { name: /Presets/ }).click();
  await app.getByRole("menuitem", { name: "Strong" }).click();
  await expect(auto).toHaveAttribute("aria-checked", "true");
  await expect(card.getByRole("slider", { name: "Reduction", exact: true })).toHaveAttribute("aria-valuenow", "24");
});

test("P12 the Ring modulator's card: a Tone knob, a Mix, and presets that set the tone", async ({ app }) => {
  await openStudio(app);
  await addModule(app, "Ring modulator");
  const card = moduleCard(app, "Ring modulator");
  for (const knob of ["Tone", "Mix"]) {
    await expect(card.getByRole("slider", { name: knob, exact: true })).toBeVisible();
  }
  await card.getByRole("button", { name: /Presets/ }).click();
  await app.getByRole("menuitem", { name: "Bell" }).click();
  await expect(card.getByRole("slider", { name: "Tone", exact: true })).toHaveAttribute("aria-valuenow", "1250");
});

test("P12 the Frequency shifter's card: a Shift knob, a Mix, and presets that set the shift", async ({ app }) => {
  await openStudio(app);
  await addModule(app, "Frequency shifter");
  const card = moduleCard(app, "Frequency shifter");
  for (const knob of ["Shift", "Mix"]) {
    await expect(card.getByRole("slider", { name: knob, exact: true })).toBeVisible();
  }
  await card.getByRole("button", { name: /Presets/ }).click();
  await app.getByRole("menuitem", { name: "Sci-fi down" }).click();
  await expect(card.getByRole("slider", { name: "Shift", exact: true })).toHaveAttribute("aria-valuenow", "-120");
});

test("P12 the Comb / resonator's card: Pitch and Amount knobs, a Mix, and presets that set them", async ({ app }) => {
  await openStudio(app);
  await addModule(app, "Comb / resonator");
  const card = moduleCard(app, "Comb / resonator");
  for (const knob of ["Pitch", "Amount", "Mix"]) {
    await expect(card.getByRole("slider", { name: knob, exact: true })).toBeVisible();
  }
  await card.getByRole("button", { name: /Presets/ }).click();
  await app.getByRole("menuitem", { name: "Pipe" }).click();
  await expect(card.getByRole("slider", { name: "Pitch", exact: true })).toHaveAttribute("aria-valuenow", "110");
  await expect(card.getByRole("slider", { name: "Amount", exact: true })).toHaveAttribute("aria-valuenow", "85");
});

test.describe("Multiband compressor card", () => {
  const card = (page: Page) => moduleCard(page, "Multiband compressor");
  const slider = (page: Page, name: string) => card(page).getByRole("slider", { name, exact: true });
  const value = async (page: Page, name: string) => Number(await slider(page, name).getAttribute("aria-valuenow"));
  const gains = (page: Page) => card(page).locator(".sfx-mb-db");
  const typeIn = async (page: Page, name: string, text: string, key = "Enter") => {
    await card(page).getByRole("button", { name: `${name} value, type to set` }).click();
    const field = card(page).getByRole("textbox", { name: `${name} value` });
    await field.fill(text);
    await field.press(key);
    await expect(field).toHaveCount(0);
  };
  /** Drag a handle by its middle. */
  const drag = async (page: Page, handle: Locator, dx: number, dy: number, release = true) => {
    const b = (await handle.boundingBox())!;
    const [x, y] = [b.x + b.width / 2, b.y + b.height / 2];
    await page.mouse.move(x, y);
    await page.mouse.down();
    await page.mouse.move(x + dx, y + dy, { steps: 5 });
    if (release) {
      await page.mouse.up();
    }
  };

  test.beforeEach(async ({ app }) => {
    await openStudio(app);
    await addModule(app, "Multiband compressor");
    await renderSettled(app);
  });

  test("P12 up and down per band, splits, a Mix, and presets that set the amounts", async ({ app }) => {
    const names = ["Low up", "Low down", "Mid up", "Mid down", "High up", "High down"];
    for (const name of [...names, "Low / mid split", "Mid / high split", "Depth", "Attack", "Release", "Mix"]) {
      await expect(slider(app, name)).toBeVisible();
    }
    await card(app).getByRole("button", { name: /Presets/ }).click();
    await app.getByRole("menuitem", { name: "Tight low end" }).click();
    expect(await value(app, "Low up")).toBe(30);
    expect(await value(app, "Low down")).toBe(100);
    expect(await value(app, "High up")).toBe(20);
  });

  test("S29 each edge drags its own amount, and one drag undoes in one step", async ({ app }) => {
    await drag(app, slider(app, "Mid up"), 0, 20);
    const up = await value(app, "Mid up");
    expect(up).toBeLessThan(65);
    expect(up % 1).toBe(0);
    expect(await value(app, "Mid down")).toBe(80);
    await expect(slider(app, "Mid up")).toBeFocused();
    await app.keyboard.press("Control+z");
    expect(await value(app, "Mid up")).toBe(80);

    // The lower edge: away from the zero line is more.
    await drag(app, slider(app, "Mid down"), 0, 10);
    expect(await value(app, "Mid down")).toBeGreaterThan(85);
    expect(await value(app, "Mid up")).toBe(80);
    await slider(app, "Mid down").dblclick();
    expect(await value(app, "Mid down")).toBe(80);
    expect(await value(app, "Low down")).toBe(80);
  });

  test("S29 Alt while dragging moves both edges of the band together", async ({ app }) => {
    await typeIn(app, "Mid down", "50");
    await app.waitForTimeout(700); // past the time in which edits join into one undo step
    await app.keyboard.down("Alt");
    await drag(app, slider(app, "Mid up"), 0, 20);
    await app.keyboard.up("Alt");
    const [up, down] = [await value(app, "Mid up"), await value(app, "Mid down")];
    expect(up).toBeLessThan(65);
    // Both moved by the same amount, so they keep their distance.
    expect(Math.abs(up - down - 30)).toBeLessThanOrEqual(1);
    expect(await value(app, "Low up")).toBe(80);
    await app.keyboard.press("Control+z");
    expect(await value(app, "Mid up")).toBe(80);
    expect(await value(app, "Mid down")).toBe(50);

    // Past a limit and back in one drag, both are where they started.
    await app.keyboard.down("Alt");
    await drag(app, slider(app, "Mid up"), 0, -60, false);
    expect(await value(app, "Mid up")).toBe(100);
    const b = (await slider(app, "Mid up").boundingBox())!;
    const start = b.y + b.height / 2 + (20 * 24 * 108) / (100 * 33); // where 80% was
    await app.mouse.move(b.x + b.width / 2, start, { steps: 5 });
    await app.mouse.up();
    // Alt let go after the button still is not the browser's.
    const prevented = await app.evaluate(
      () => !document.activeElement!.dispatchEvent(new KeyboardEvent("keyup", { key: "Alt", bubbles: true, cancelable: true }))
    );
    expect(prevented).toBe(true);
    await app.keyboard.up("Alt");
    expect(Math.abs((await value(app, "Mid up")) - 80)).toBeLessThanOrEqual(1);
    expect(Math.abs((await value(app, "Mid down")) - 50)).toBeLessThanOrEqual(1);
  });

  test("S29 an amount of 0 can still be grabbed, both ways", async ({ app }) => {
    for (const [name, dy] of [["Low up", -30], ["Low down", 30]] as const) {
      await typeIn(app, name, "0");
      expect(await value(app, name)).toBe(0);
      await drag(app, slider(app, name), 0, dy);
      expect(await value(app, name)).toBeGreaterThan(20);
    }
  });

  test("S29 the splits drag by line or tag and stay an octave apart", async ({ app }) => {
    const lines = card(app).locator(".sfx-mb-split-line");
    await drag(app, lines.nth(0), 40, 0);
    expect(await value(app, "Low / mid split")).toBeGreaterThan(200);
    // Pushed at each other, each stops an octave from the one that stays.
    await drag(app, slider(app, "Mid / high split"), -300, 0);
    const low = await value(app, "Low / mid split");
    expect(await value(app, "Mid / high split")).toBe(Math.max(500, 2 * low));
    await drag(app, slider(app, "Low / mid split"), 300, 0);
    expect(await value(app, "Low / mid split")).toBeCloseTo((await value(app, "Mid / high split")) / 2, 0);
    await typeIn(app, "Low / mid split", "1k");
    expect(await value(app, "Low / mid split")).toBeCloseTo((await value(app, "Mid / high split")) / 2, 0);
  });

  test("S29 the handles take the slider keys, in Tab order from low to high", async ({ app }) => {
    await slider(app, "Low up").focus();
    const order = [
      "Low up",
      "Low down",
      "Low / mid split",
      "Mid up",
      "Mid down",
      "Mid / high split",
      "High up",
      "High down",
    ];
    for (const name of order) {
      await expect(slider(app, name)).toBeFocused();
      const before = await value(app, name);
      await app.keyboard.press("ArrowUp");
      expect(await value(app, name)).toBeGreaterThan(before);
      await app.keyboard.press("PageDown");
      expect(await value(app, name)).toBeLessThan(before);
      // After a handle comes its typed value.
      await app.keyboard.press("Tab");
      await expect(card(app).getByRole("button", { name: `${name} value, type to set` })).toBeFocused();
      await app.keyboard.press("Tab");
    }
    await slider(app, "Mid up").focus();
    await app.keyboard.press("End");
    expect(await value(app, "Mid up")).toBe(100);
    await app.keyboard.press("Home");
    expect(await value(app, "Mid up")).toBe(0);
    expect(await keydownPrevented(app, { key: "ArrowRight", code: "ArrowRight", shiftKey: true })).toBe(true);
    await expect(slider(app, "Mid up")).toHaveAttribute("aria-valuetext", "0.1%");
  });

  test("S29 a value can be typed; Escape keeps the old one and the Studio open", async ({ app }) => {
    await typeIn(app, "High down", "35");
    expect(await value(app, "High down")).toBe(35);
    await typeIn(app, "High down", "80", "Escape");
    expect(await value(app, "High down")).toBe(35);
    await expect(card(app).getByRole("button", { name: "High down value, type to set" })).toBeFocused();
    await expect(card(app)).toBeVisible();
    // Opened and left as it was: not an edit, so undo still reaches the last real one.
    await card(app).getByRole("button", { name: "Mid up value, type to set" }).click();
    await app.keyboard.press("Tab");
    await slider(app, "Low up").focus();
    await app.keyboard.press("Control+z");
    expect(await value(app, "High down")).toBe(80);
    await typeIn(app, "Mid / high split", "4k");
    expect(await value(app, "Mid / high split")).toBe(4000);
  });

  test("P13 the bands show their range while stopped and their gain while playing", async ({ app }) => {
    await expect(card(app).locator(".sfx-mb-range")).toHaveCount(3);
    await expect(card(app).locator(".sfx-mb-input")).toHaveCount(1);
    await expect(gains(app)).toHaveCount(0);
    await studioPlayButton(app).click();
    await expect(gains(app)).toHaveCount(3);
    await expect(gains(app).first()).toHaveText(/^[+-]?\d+\.\d dB$/);
    await expect(card(app).locator(".sfx-mb-now")).toHaveCount(3);
    await studioPlayButton(app).click();
    await expect(gains(app)).toHaveCount(0);
    // Bypassed it does nothing: no range either.
    await card(app).getByRole("switch").first().click();
    await expect(card(app).locator(".sfx-mb-range")).toHaveCount(0);
  });
});
