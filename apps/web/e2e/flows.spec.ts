// SPDX-License-Identifier: AGPL-3.0-or-later
import { expect, test } from "@playwright/test";

// Needs the API (and a worker for the job test) behind the web app's /api rewrite.
// A fresh email per run keeps the flows independent of what is already in the database.
const stamp = `${Date.now()}-${Math.floor(Math.random() * 1e6)}`;
const email = `e2e-${stamp}@studio.test`;
const password = "correct horse battery";

// 8x8 red PNG
const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAEklEQVR4nGP4z8CAFWEXHbQSACj/P8Fu7N9hAAAAAElFTkSuQmCC",
  "base64",
);

test.describe.configure({ mode: "serial" });

test("sign up, create a project, sign out, sign in again", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveURL(/\/signin/);

  await page.getByRole("link", { name: /create an account/i }).click();
  await page.getByLabel("Your name").fill("Ada Lovelace");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill("short");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByText("Use at least 10 characters.")).toBeVisible();

  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Create account" }).click();

  // lands in the personal workspace, no setup screens
  await expect(page.getByRole("heading", { name: /, Ada\.$/ })).toBeVisible();
  await expect(page.getByTestId("empty-state")).toBeVisible();
  // one org only: no switcher
  await expect(page.getByLabel("Organisation")).toHaveCount(0);

  await page.getByRole("button", { name: "New project" }).first().click();
  const dialog = page.getByRole("dialog", { name: "New project" });
  await dialog.getByLabel("Working title").fill("The Count");
  await dialog.getByRole("button", { name: "Create project" }).click();
  await expect(page).toHaveURL(/\/p\/[0-9a-f-]+$/);
  await expect(page.getByRole("heading", { name: "The Count" })).toBeVisible();

  await page.getByRole("link", { name: "Desk" }).first().click();
  await expect(page.getByTestId("project-folder").filter({ hasText: "The Count" })).toBeVisible();

  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await expect(page).toHaveURL(/\/signin/);
  await page.goto("/");
  await expect(page).toHaveURL(/\/signin/);

  // wrong password: one generic message
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill("not the password");
  await page.getByRole("button", { name: "Sign in" }).click();
  // scoped to the form: Next's route announcer is also role=alert
  await expect(page.getByRole("form", { name: "Sign in" }).getByRole("alert")).toHaveText("Email or password is incorrect.");

  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: /, Ada\.$/ })).toBeVisible();
  await expect(page.getByTestId("project-folder").filter({ hasText: "The Count" })).toBeVisible();
});

test("upload an image, see it through a signed URL, and watch a demo job stream", async ({ page }) => {
  await page.goto("/signin");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByTestId("project-folder").filter({ hasText: "The Count" }).click();
  await expect(page.getByRole("heading", { name: "The Count" })).toBeVisible();

  // assets moved off the desk onto the project's Assets page (projects-and-board)
  await page.getByRole("link", { name: "Assets" }).click();
  await page.getByLabel("Upload files").setInputFiles({ name: "still.png", mimeType: "image/png", buffer: PNG });
  const img = page.getByTestId("assets").getByRole("img", { name: "still.png" });
  await expect(img).toBeVisible();
  const src = await img.getAttribute("src");
  expect(src).toMatch(/^\/api\/media\//);
  // the browser actually decoded the image served from the signed URL
  await expect.poll(() => img.evaluate((el: HTMLImageElement) => el.complete && el.naturalWidth)).toBe(8);

  // a file pretending to be a PNG is refused
  await page
    .getByLabel("Upload files")
    .setInputFiles({ name: "photo.png", mimeType: "image/png", buffer: Buffer.from("<html><body>hi</body></html>") });
  await expect(page.locator(".toasts").getByRole("alert").filter({ hasText: "photo.png" })).toBeVisible();

  // demo job: progress arrives over SSE through the web origin
  const events: string[] = [];
  page.on("response", (r) => {
    if (r.url().includes("/api/jobs/") && r.url().includes("/events")) events.push(r.url());
  });
  await page.getByRole("button", { name: "Run a demo job" }).click();
  const job = page.getByTestId("job-progress");
  await expect(job).toBeVisible();
  await expect(job.locator("ol li").first()).toBeVisible({ timeout: 30_000 });
  await expect(job).toHaveAttribute("data-state", "succeeded", { timeout: 60_000 });
  expect(await job.locator("ol li").count()).toBeGreaterThanOrEqual(2);
  expect(events.every((u) => new URL(u).origin === new URL(page.url()).origin)).toBe(true);
  expect(events.length).toBeGreaterThan(0);
});
