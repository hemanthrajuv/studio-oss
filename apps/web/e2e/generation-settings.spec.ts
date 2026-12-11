// SPDX-License-Identifier: AGPL-3.0-or-later
import { expect, test, type Page } from "@playwright/test";

// generation-core 10.1: Settings → Models and Providers, and project model settings.
// Needs the API behind /api in dev (STUDIO_ENV=dev lists the mock provider). No provider is called:
// saving a ComfyUI account only checks its address, and the mock provider is free and local.

const stamp = `${Date.now()}-${Math.floor(Math.random() * 1e6)}`;
const password = "correct horse battery";
const secret = `sk-gcweb-${stamp}-x9876`;

async function signUp(page: Page, name: string, email: string) {
  await page.goto("/signup");
  await page.getByLabel("Your name").fill(name);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: new RegExp(`, ${name.split(" ")[0]}\\.$`) })).toBeVisible();
}

async function newProject(page: Page, title: string) {
  await page.getByRole("button", { name: "New project" }).first().click();
  const dialog = page.getByRole("dialog", { name: "New project" });
  await dialog.getByLabel("Working title").fill(title);
  await dialog.getByRole("button", { name: "Create project" }).click();
  await expect(page).toHaveURL(/\/p\/[0-9a-f-]+$/);
  return page.url().split("/p/")[1];
}

test("10.1 save a provider key (last four only), set workspace and project keyframe models, see the licence badge", async ({ page }) => {
  await signUp(page, "Gia Models", `gcweb-models-${stamp}@studio.test`);

  // Settings → Providers: ComfyUI address plus a key; only the last four come back.
  await page.goto("/settings");
  await page.getByRole("link", { name: "Providers" }).click();
  await expect(page.getByRole("heading", { name: "Providers" })).toBeVisible();
  const comfy = page.locator('[data-provider="comfyui"]');
  await expect(comfy.getByText("not set up")).toBeVisible();
  // a private address is refused (SSRF guard) and the reason is shown
  await comfy.getByLabel("ComfyUI address").fill("http://127.0.0.1:8188");
  await comfy.getByRole("button", { name: "Save" }).click();
  await expect(comfy.getByRole("alert")).toBeVisible();
  // a public address is only checked, never called, on save
  await comfy.getByLabel("ComfyUI address").fill("https://example.com:8188");
  await comfy.getByLabel("API key").fill(secret);
  const saved = page.waitForResponse((r) => r.url().includes("/api/providers/comfyui/account") && r.request().method() === "PUT");
  await comfy.getByRole("button", { name: "Save" }).click();
  const res = await saved;
  expect(res.status()).toBe(200);
  expect(await res.text()).not.toContain(secret);
  await expect(comfy.getByTestId("key-saved")).toHaveText(/ends in 9876/);
  await expect(comfy.getByText("set up", { exact: true })).toBeVisible();
  await expect(comfy.getByLabel("API key")).toHaveValue("");
  await page.reload();
  await expect(comfy.getByTestId("key-saved")).toHaveText(/ends in 9876/);
  expect(await page.content()).not.toContain(secret);
  const list = await page.request.get("/api/providers");
  expect(await list.text()).not.toContain(secret);

  // Settings links both model pages: the model for each step (Models) and the learning-loop's per-scenario picks.
  await page.goto("/settings");
  const generation = page.getByRole("region", { name: "Generation" });
  await generation.getByRole("link", { name: "Model picks", exact: true }).click();
  await expect(page).toHaveURL(/\/models$/);
  await expect(page.getByRole("heading", { name: "Model picks", exact: true })).toBeVisible();
  await page.goto("/settings");

  // Settings → Models: ComfyUI's Qwen-Image is now available; it carries a research-only badge.
  await generation.getByRole("link", { name: "Models", exact: true }).click();
  await expect(page).toHaveURL(/\/settings\/models$/);
  await expect(page.getByRole("heading", { name: "Models", exact: true })).toBeVisible();
  const steps = page.getByTestId("steps-company");
  const draftRow = steps.locator('tr[data-step="keyframe_draft"]:not([data-band])');
  await draftRow.getByLabel("Keyframe draft model").selectOption("comfyui:qwen-image");
  await expect(page.getByText("Model saved.")).toBeVisible();
  await expect(draftRow.getByTestId("licence-badge")).toHaveText("research only");
  const finalRow = steps.locator('tr[data-step="keyframe_final"]');
  await finalRow.getByLabel("Keyframe final model").selectOption("mock:image");
  await expect(finalRow.getByTestId("licence-badge")).toHaveText("commercial use allowed");
  // a band row under video
  const hard = steps.locator('tr[data-step="video_final"][data-band="hard"]');
  await hard.getByLabel("Video final model for hard shots").selectOption("comfyui:wan-i2v");
  await expect(hard.getByTestId("licence-badge")).toHaveText("commercial use allowed");
  // the catalogue lists the licence source
  await expect(page.getByTestId("catalogue").locator('tr[data-model="comfyui:qwen-image"]').getByRole("link", { name: "Licence source" })).toBeVisible();

  // Project settings: client work warns about the research-only draft model; the project overrides it.
  await page.goto("/");
  const projectId = await newProject(page, `Models ${stamp}`);
  await page.getByRole("navigation", { name: "Project" }).getByRole("link", { name: "Models", exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`/p/${projectId}/settings/models$`));
  const proj = page.getByTestId("steps-project");
  const pDraft = proj.locator('tr[data-step="keyframe_draft"]:not([data-band])');
  await expect(pDraft.getByLabel("Keyframe draft model")).toHaveValue("");
  await expect(pDraft.getByText("Uses Qwen-Image")).toBeVisible();
  await expect(pDraft.getByTestId("licence-badge")).toHaveText("research only");
  await expect(pDraft.getByRole("note")).toHaveCount(0); // private by default: no warning

  await page.getByRole("radiogroup", { name: "Intended use" }).getByText("Client", { exact: true }).click();
  await expect(page.getByRole("radio", { name: "Client" })).toBeChecked();
  await page.getByLabel("Release territories").fill("us, in");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByText("Intended use saved.")).toBeVisible();
  await expect(page.getByLabel("Release territories")).toHaveValue("IN, US");
  await expect(pDraft.getByRole("note").first()).toContainText(/research/i);

  await pDraft.getByLabel("Keyframe draft model").selectOption("mock:image");
  await expect(page.getByText("Project model saved.")).toBeVisible();
  await expect(pDraft.getByTestId("licence-badge")).toHaveText("commercial use allowed");
  await expect(pDraft.getByRole("note")).toHaveCount(0);
  await page.reload();
  await expect(pDraft.getByLabel("Keyframe draft model")).toHaveValue("mock:image");

  // other projects still use the workspace's model
  const settings = await (await page.request.get("/api/settings/models")).json();
  expect(settings.steps.find((s: { step: string }) => s.step === "keyframe_draft").model_id).toBe("comfyui:qwen-image");
  await page.screenshot({ path: "../../recordings/qa/gcweb/project-models.png", fullPage: true });
  await page.goto("/settings/models");
  await expect(page.getByTestId("catalogue").locator("[data-model]").first()).toBeVisible();
  await expect(page.getByTestId("steps-company")).toBeVisible();
  await page.screenshot({ path: "../../recordings/qa/gcweb/workspace-models.png", fullPage: true });
  await page.goto("/settings/providers");
  await expect(page.locator('[data-provider="comfyui"]')).toBeVisible();
  await page.screenshot({ path: "../../recordings/qa/gcweb/providers.png", fullPage: true });
});
