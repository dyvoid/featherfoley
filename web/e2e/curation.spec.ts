// Favorites, tags and notes on the host machine go through the shared commands (ADR 0013), the
// same ones the CLI and MCP run, so every client gets one behaviour.
import { expect, inspector, row, test } from "./fixtures";

test.describe("curation on the host", () => {
  test("adding and removing a tag sends the tag command and shows the result", async ({
    app,
    api,
  }) => {
    await expect(row(app, 0)).toBeVisible();
    const box = inspector(app).getByRole("textbox", { name: "Add tag" });
    await box.fill("  Rain ");
    await box.press("Enter");
    await expect(inspector(app).getByRole("button", { name: "Remove tag Rain" })).toBeVisible();
    // A tag the sound has in another letter case is not added twice.
    await box.fill("rain");
    await box.press("Enter");
    await expect.poll(() => api.callsTo("POST /api/commands/tag").length).toBe(2);
    await expect(inspector(app).getByRole("button", { name: /^Remove tag/ })).toHaveCount(1);

    await inspector(app).getByRole("button", { name: "Remove tag Rain" }).click();
    await expect(inspector(app).getByRole("button", { name: /^Remove tag/ })).toHaveCount(0);
    expect(api.userTags.get("f0")).toEqual([]);
  });

  test("a note is saved on blur, and spaces around it alone are no change", async ({
    app,
    api,
  }) => {
    await expect(row(app, 0)).toBeVisible();
    const note = inspector(app).getByRole("textbox", { name: "Notes" });
    await note.fill("  door slam take 3 ");
    await note.blur();
    await expect.poll(() => api.notes.get("f0")).toBe("door slam take 3");
    await note.focus();
    await note.blur();
    await note.focus();
    await note.blur();
    expect(api.callsTo("POST /api/commands/note")).toHaveLength(1);
  });

  test("a refused change shows the server's reason", async ({ app, page }) => {
    await expect(row(app, 0)).toBeVisible();
    await page.route("**/api/commands/tag", (route) =>
      route.fulfill({
        status: 400,
        contentType: "application/json",
        body: JSON.stringify({
          error: { code: "invalid_argument", message: "add: tags are at most 100 characters" },
        }),
      })
    );
    const box = inspector(app).getByRole("textbox", { name: "Add tag" });
    await box.fill("x".repeat(101));
    await box.press("Enter");
    await expect(inspector(app).getByText("add: tags are at most 100 characters")).toBeVisible();
  });
});
