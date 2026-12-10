// Remote (LAN) client: controls that write to the library or the host are hidden. Rule L21.
// Spec: docs/testing/keyboard-contract.md
import { downloadDialog, expect, foldersModal, inspector, openStudio, row, test } from "./fixtures";

const foldersButton = (page: import("@playwright/test").Page) =>
  page.locator(".sfx-command-actions").getByRole("button", { name: /^Folders/ });

test.describe("LAN client", () => {
  test.use({ apiOptions: { isLocal: false } });

  test("L21 R does nothing and reveal/copy-path controls are not rendered", async ({
    app,
    api,
  }) => {
    await expect(row(app, 0)).toBeVisible();
    await expect(row(app, 0).getByRole("button", { name: "Find similar sounds" })).toBeVisible();
    await expect(
      row(app, 0).getByRole("button", { name: "Reveal file in Explorer" })
    ).toHaveCount(0);

    await app.keyboard.press("r");
    await expect(inspector(app)).toBeVisible(); // open by default
    await expect(inspector(app).getByRole("button", { name: "Reveal file in Explorer" })).toHaveCount(0);
    await expect(inspector(app).getByRole("button", { name: "Copy file path" })).toHaveCount(0);
    expect(api.callsTo("POST /api/files/f0/reveal")).toHaveLength(0);
  });

  test("L21 no folder controls are rendered", async ({ app }) => {
    await expect(row(app, 0)).toBeVisible();
    await expect(foldersButton(app)).toHaveCount(0);
    await expect(app.getByText("Show in Explorer", { exact: true })).toHaveCount(0);
    await expect(app.getByText("Favorite", { exact: true })).toHaveCount(0);
    await expect(app.getByRole("button", { name: /Manage folders/ })).toHaveCount(0);
    await expect(foldersModal(app)).toHaveCount(0);
  });

  test("L21 favorites, tags and notes are not rendered and F does nothing", async ({
    app,
    api,
  }) => {
    await expect(row(app, 0)).toBeVisible();
    await expect(
      row(app, 0).getByRole("button", { name: /to favorites|from favorites/ })
    ).toHaveCount(0);
    await expect(inspector(app).getByText("Curation")).toHaveCount(0);
    await expect(inspector(app).getByPlaceholder("Add tag")).toHaveCount(0);
    await app.getByRole("button", { name: /^Filters/ }).click();
    await expect(app.getByRole("checkbox", { name: /Loopable only/ })).toBeVisible();
    await expect(app.getByRole("checkbox", { name: /Favorites only/ })).toHaveCount(0);
    await expect(app.getByRole("combobox", { name: "Tag" })).toHaveCount(0);
    await app.keyboard.press("Escape");
    await app.keyboard.press("f");
    expect(api.callsTo("POST /api/commands/favorite")).toHaveLength(0);
  });

  test("L21 the Studio has no Save to Library; Ctrl+S downloads instead", async ({ app, api }) => {
    await openStudio(app);
    await expect(app.getByRole("button", { name: /Save to Library/i })).toHaveCount(0);
    await app.keyboard.press("Control+s");
    await expect(downloadDialog(app)).toBeVisible();
    await expect(app.getByRole("dialog", { name: /Save to library/i })).toHaveCount(0);
    expect(api.callsTo("POST /api/library/save")).toHaveLength(0);
  });

  test("L21 the Studio has no Show in Explorer button", async ({ app }) => {
    await openStudio(app);
    await expect(app.getByRole("button", { name: /Show in Explorer/ })).toHaveCount(0);
  });

  test.describe("nothing set up yet", () => {
    test.use({ apiOptions: { isLocal: false, roots: [], total: 0 } });
    test("L21 first-run screen explains setup happens on the host", async ({
      page,
      api,
      pageErrors,
    }) => {
      void api;
      void pageErrors;
      await page.goto("/");
      await expect(page.getByText(/on the machine that hosts it/)).toBeVisible();
      await expect(page.getByRole("button", { name: /Add folder/ })).toHaveCount(0);
    });
  });
});

test.describe("host machine", () => {
  test("L21 reveal, folder, favorite and save controls are present when is_local is true", async ({
    app,
  }) => {
    await expect(row(app, 0).getByRole("button", { name: "Reveal file in Explorer" })).toBeVisible();
    await expect(row(app, 0).getByRole("button", { name: "Add to favorites" })).toBeVisible();
    await expect(foldersButton(app)).toBeVisible();
    await openStudio(app);
    await expect(app.getByRole("button", { name: /Save to Library/i })).toBeVisible();
  });
});
