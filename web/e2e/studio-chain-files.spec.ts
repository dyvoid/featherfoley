// Save chain and Load chain (S31, S32, P20). Spec: docs/testing/keyboard-contract.md
import type { Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import type { ChainFile } from "../src/editor/chain/model";
import {
  addModule,
  expect,
  moduleCard,
  moduleRow,
  openStudio,
  playheadAdvances,
  renderSettled,
  setKnob,
  setTrimStart,
  studioShell,
  test,
  trimStartField,
} from "./fixtures";

const saveButton = (page: Page) => studioShell(page).getByRole("button", { name: "Save chain" });
const loadButton = (page: Page) => studioShell(page).getByRole("button", { name: "Load chain" });
const popover = (page: Page) => page.getByRole("dialog", { name: "Save chain" });
const nameField = (page: Page) => popover(page).getByRole("textbox", { name: "Chain name" });
const menu = (page: Page) => page.getByRole("menu", { name: "Load chain" });
const item = (page: Page, name: string) => menu(page).getByRole("menuitem", { name });
const names = async (page: Page) =>
  (await studioShell(page).locator(".sfx-chain-row-name").allTextContents()).map((t) => t.trim());

const RADIO: ChainFile = {
  version: 1,
  modules: [
    { id: "output", type: "gain", version: 1, enabled: true, params: { gain_db: 4 } },
    { id: "r", type: "reverse", version: 1, enabled: false, params: {} },
  ],
  output_gain_db: -5,
  mono: "off",
};

test.describe("on the host", () => {
  test.use({ apiOptions: { chains: { "Radio voice": RADIO, Broken: RADIO } } });
  test.beforeEach(async ({ app }) => {
    await openStudio(app);
  });

  test("P20 save keeps switches and Output, not the trim; a name in use asks to replace", async ({
    app,
    api,
  }) => {
    await expect(saveButton(app)).toHaveCount(0);
    await addModule(app, "Gain");
    await addModule(app, "Reverse");
    await moduleRow(app, "Reverse").getByRole("switch").click();
    await setTrimStart(app, 500);
    // Every module bypassed at once is not part of a saved chain.
    await studioShell(app).getByRole("switch", { name: "All modules on" }).click();
    await saveButton(app).click();
    const save = popover(app).getByRole("button", { name: "Save", exact: true });
    await expect(save).toBeDisabled();
    await nameField(app).fill("Door");
    await save.click();
    await expect(popover(app)).toHaveCount(0);
    const saved = api.opts.chains["Door"];
    expect(saved.modules.map((m) => [m.type, m.enabled])).toEqual([["gain", true], ["reverse", false]]);
    expect(Object.keys(saved).sort()).toEqual(["modules", "mono", "output_gain_db", "version"]);

    await setKnob(app, "Gain", "Gain", "3");
    await saveButton(app).click();
    await nameField(app).fill("door");
    await popover(app).getByRole("button", { name: "Replace" }).click();
    await expect(popover(app)).toHaveCount(0);
    expect(api.opts.chains["Door"].modules[0].params.gain_db).toBe(3);
  });

  test("P20 a refused name says why and the popover stays", async ({ app }) => {
    await addModule(app, "Gain");
    await saveButton(app).click();
    await nameField(app).fill("a/b");
    await app.keyboard.press("Enter");
    await expect(popover(app).getByRole("alert")).toHaveText("A name cannot contain /");
    await expect(nameField(app)).toBeFocused();
    await nameField(app).fill("ab");
    await expect(popover(app).getByRole("alert")).toHaveCount(0);
  });

  test("P20 load replaces the chain in one undo step and keeps the trim", async ({ app }) => {
    await addModule(app, "Clipper");
    await setTrimStart(app, 500);
    await studioShell(app).getByRole("switch", { name: "All modules on" }).click();
    await loadButton(app).click();
    await item(app, "Radio voice").click();
    await expect(menu(app)).toHaveCount(0);
    await expect.poll(() => names(app)).toEqual(["Gain", "Reverse"]);
    await expect(moduleRow(app, "Reverse").getByRole("switch")).toHaveAttribute("aria-checked", "false");
    await expect(moduleCard(app, "Gain").getByRole("slider", { name: "Gain" })).toHaveAttribute(
      "aria-valuenow",
      "4"
    );
    await expect(studioShell(app).getByRole("switch", { name: "All modules on" })).toHaveAttribute(
      "aria-checked",
      "true"
    );
    await expect(studioShell(app).locator(".sfx-chain-output-row")).toHaveAttribute("aria-current", "true");
    await expect(trimStartField(app)).toHaveValue("0.500s");
    await renderSettled(app);

    // Nothing kept focus after the mouse pick: Space plays (S1).
    await app.keyboard.press("Space");
    await playheadAdvances(app);
    await app.keyboard.press("Space");

    await app.keyboard.press("Control+z");
    await expect.poll(() => names(app)).toEqual(["Clipper"]);
    await expect(trimStartField(app)).toHaveValue("0.500s");
  });

  test("P20 a chain that cannot be read shows why and changes nothing", async ({ app }) => {
    await addModule(app, "Gain");
    await loadButton(app).click();
    await item(app, "Broken").click();
    await expect(app.getByRole("alert")).toContainText("Could not load the chain");
    expect(await names(app)).toEqual(["Gain"]);
  });

  test("P20 the folder item opens the folder; the list is read again each time", async ({ app, api }) => {
    await loadButton(app).click();
    await item(app, "Open chains folder").click();
    await expect.poll(() => api.callsTo("POST /api/chains/reveal").length).toBe(1);
    api.opts.chains = {};
    await loadButton(app).click();
    await expect(menu(app).getByText("No saved chains yet")).toBeVisible();
    await expect(menu(app).getByRole("menuitem")).toHaveCount(1);
    await app.mouse.click(700, 20);
    await expect(menu(app)).toHaveCount(0);
  });

  test("S31 Load chain by keyboard: arrows move, Escape closes only the menu, Enter loads", async ({
    app,
  }) => {
    await loadButton(app).focus();
    await app.keyboard.press("Enter");
    await expect(item(app, "Broken")).toBeFocused();
    await app.keyboard.press("ArrowUp");
    await expect(item(app, "Open chains folder")).toBeFocused();
    await app.keyboard.press("Escape");
    await expect(menu(app)).toHaveCount(0);
    await expect(loadButton(app)).toBeFocused();
    await app.keyboard.press("Enter");
    await expect(item(app, "Broken")).toBeFocused();
    await app.keyboard.press("ArrowDown");
    await app.keyboard.press("Enter");
    await expect.poll(() => names(app)).toEqual(["Gain", "Reverse"]);
    await expect(loadButton(app)).toBeFocused();
  });

  test("S32 Save chain by keyboard: typing, Enter, Escape and Tab", async ({ app, api }) => {
    await addModule(app, "Gain");
    await saveButton(app).focus();
    await app.keyboard.press("Enter");
    await expect(nameField(app)).toBeFocused();
    await app.keyboard.press("Enter"); // no name yet
    await expect(popover(app)).toBeVisible();
    // Letters that are Studio shortcuts are typed.
    await app.keyboard.type("bcd");
    await expect(nameField(app)).toHaveValue("bcd");
    await app.keyboard.press("Escape");
    await expect(popover(app)).toHaveCount(0);
    await expect(saveButton(app)).toBeFocused();

    await app.keyboard.press("Enter");
    await expect(nameField(app)).toHaveValue("");
    await app.keyboard.type("One");
    await app.keyboard.press("Enter");
    await expect(popover(app)).toHaveCount(0);
    await expect(saveButton(app)).toBeFocused();
    expect(api.callsTo("POST /api/chains")).toHaveLength(1);

    await app.keyboard.press("Enter");
    await app.keyboard.type("Two");
    for (let i = 0; i < 3; i++) await app.keyboard.press("Tab");
    await expect(popover(app)).toHaveCount(0);
  });

  test("P20 on a short window both popups are whole", async ({ app }) => {
    await addModule(app, "Gain");
    await app.setViewportSize({ width: 1024, height: 560 });
    for (const [button, popup] of [
      [saveButton(app), popover(app)],
      [loadButton(app), menu(app)],
    ]) {
      await button.click();
      await expect(popup).toBeInViewport({ ratio: 1 });
      await app.keyboard.press("Escape");
      await expect(popup).toHaveCount(0);
    }
  });
});

test.describe("from another machine on the LAN", () => {
  test.use({ apiOptions: { isLocal: false, chains: { "Radio voice": RADIO } } });

  test("P20 Save chain downloads a file, Load chain opens one, nothing is written", async ({
    app,
    api,
  }) => {
    await openStudio(app);
    await addModule(app, "Clipper");
    await saveButton(app).click();
    await nameField(app).fill("Heavy door");
    const download = app.waitForEvent("download");
    await popover(app).getByRole("button", { name: "Download" }).click();
    const file = await download;
    expect(file.suggestedFilename()).toBe("Heavy door.json");
    const text = readFileSync(await file.path(), "utf-8");
    expect((JSON.parse(text) as ChainFile).modules[0].type).toBe("clipper");

    await loadButton(app).click();
    await item(app, "Radio voice").click();
    await expect.poll(() => names(app)).toEqual(["Gain", "Reverse"]);

    const open = async (body: string) => {
      const chooser = app.waitForEvent("filechooser");
      await loadButton(app).click();
      await item(app, "Open chain file…").click();
      await (await chooser).setFiles({
        name: "x.json",
        mimeType: "application/json",
        buffer: Buffer.from(body),
      });
    };
    await open(text);
    await expect.poll(() => names(app)).toEqual(["Clipper"]);
    await open("[1]");
    await expect(app.getByRole("alert")).toContainText("x.json is not a chain file");
    expect(await names(app)).toEqual(["Clipper"]);
    expect(api.calls.filter((c) => c === "POST /api/chains")).toHaveLength(0);
    expect(api.callsTo("POST /api/chains/reveal")).toHaveLength(0);
  });
});
