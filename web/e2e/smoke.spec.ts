import { expect, openStudio, row, selectedIndex, studioShell, test } from "./fixtures";

test("library loads results from the mocked API", async ({ app, api }) => {
  await expect(row(app, 0)).toContainText("snd0.wav");
  expect(api.callsTo("POST /api/search").length).toBeGreaterThan(0);
  expect(await selectedIndex(app)).toBe(0);
});

test("studio opens and decodes the selected file", async ({ app }) => {
  await openStudio(app);
  await expect(studioShell(app)).toBeVisible();
});

test("the brand mark lights while a sound plays, in the Library and the Studio", async ({ app }) => {
  const live = app.locator(".sfx-brand-mark.is-live");
  await expect(live).toHaveCount(0);
  await app.keyboard.press("Space");
  await expect(row(app, 0)).toHaveClass(/is-playing/);
  await expect(live).toHaveCount(1);
  await app.keyboard.press("Space");
  await expect(live).toHaveCount(0);

  await openStudio(app);
  await app.keyboard.press("Space");
  await expect(live).toHaveCount(1);
  await app.keyboard.press("Space");
  await expect(live).toHaveCount(0);
});
