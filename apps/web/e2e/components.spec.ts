// SPDX-License-Identifier: AGPL-3.0-or-later
import { expect, test } from "@playwright/test";

const COMPONENTS = [
  "AppShell",
  "Button",
  "Input",
  "Field",
  "Card",
  "Badge",
  "Tabs",
  "Dialog",
  "Toast",
  "EmptyState",
  "JobProgress",
];

test("dev components page renders every component", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("/dev/components");

  await expect(page.locator("header.slate")).toBeVisible();
  for (const name of COMPONENTS) {
    await expect(page.locator(`[data-component="${name}"]`), name).toBeVisible();
  }

  // design tokens are live
  const desk = await page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue("--desk").trim());
  expect(desk).toBe("#d9dcd6");

  // Tabs switch
  await page.getByRole("tab", { name: "Script" }).click();
  await expect(page.getByText("The script page.")).toBeVisible();

  // Dialog opens and closes
  await page.getByRole("button", { name: "Open dialog" }).click();
  const dialog = page.getByRole("dialog", { name: "New project" });
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "Close" }).click();
  await expect(dialog).toBeHidden();

  // Toast appears
  await page.getByRole("button", { name: "Show a toast" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Saved." })).toBeVisible();

  // JobProgress follows the canned stream to the end
  const job = page.getByTestId("job-progress");
  await expect(job).toHaveAttribute("data-state", "succeeded", { timeout: 15_000 });
  await expect(job.getByText("Drafting three loglines")).toBeVisible();

  expect(errors).toEqual([]);
});
