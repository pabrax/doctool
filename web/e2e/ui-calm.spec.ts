import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import path from "node:path";

test.describe("phone", () => {
  test.use({ viewport: { width: 390, height: 800 } });

  test("a very long filename does not widen the tool page (F1)", async ({ page }) => {
    await page.goto("/tools/merge");
    await page.getByTestId("file-input").setInputFiles({
      name: `${"averylongfilename".repeat(8)}.pdf`,
      mimeType: "application/pdf",
      buffer: Buffer.from("%PDF-1.7"),
    });
    await expect(page.getByRole("list", { name: "Files" })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  });

  test("long filenames wrap in the rejection message and in the result (F1)", async ({ page }) => {
    const long = "averylongfilename".repeat(8);
    const width = () => page.evaluate(() => document.documentElement.scrollWidth);
    await page.goto("/tools/rotate");
    const input = page.getByTestId("file-input");

    await input.setInputFiles({ name: `${long}.txt`, mimeType: "text/plain", buffer: Buffer.from("x") });
    await expect(page.getByRole("alert")).toBeVisible();
    expect(await width()).toBeLessThanOrEqual(390);

    const buffer = readFileSync(path.join(import.meta.dirname, ".fixtures", "alpha.pdf"));
    await input.setInputFiles({ name: `${long}.pdf`, mimeType: "application/pdf", buffer });
    await page.getByRole("button", { name: "Run", exact: true }).click();
    await expect(page.getByRole("heading", { name: "Done" })).toBeVisible();
    expect(await width()).toBeLessThanOrEqual(390);
  });

  test("a server error naming a long file wraps (F1)", async ({ page }) => {
    await page.goto("/tools/rotate");
    const name = `${"averylongfilename".repeat(8)}.pdf`;
    await page.getByTestId("file-input").setInputFiles({ name, mimeType: "application/pdf", buffer: Buffer.from("junk") });
    await page.getByRole("button", { name: "Run", exact: true }).click();
    await expect(page.getByRole("alert")).toContainText("averylongfilename");
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  });

  test("the menu is a drawer that closes by button, Escape and backdrop (F2)", async ({ page }) => {
    await page.goto("/");
    const menu = page.getByRole("button", { name: "Menu" });
    const nav = page.getByRole("navigation", { name: "Tools" });
    const close = page.getByRole("button", { name: "Close menu" });

    await menu.click();
    await expect(close).toBeFocused();
    await expect(close).toBeInViewport();
    await close.click();
    await expect(nav).toBeHidden();
    await expect(menu).toBeFocused();

    await menu.click();
    await page.keyboard.press("Escape");
    await expect(nav).toBeHidden();

    await menu.click();
    await page.getByTestId("menu-backdrop").click({ position: { x: 370, y: 400 } });
    await expect(nav).toBeHidden();
  });
});
