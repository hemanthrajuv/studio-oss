// SPDX-License-Identifier: AGPL-3.0-or-later
import { expect, test } from "@playwright/test";
import { makeShot, newProject, openGateD, setModel, signUp } from "./gen-helpers";
import { projectWithDrafts } from "./review-helpers";

// generation-core 10.2: the shot workspace with the mock provider (free drafts, a test price on finals).
// Needs the API behind /api in dev (the mock provider listed) and a worker serving the gen pool.
// Nothing calls a paid provider: mock:image renders a PNG locally; mock_price_usd only prices the quote.

const stamp = `${Date.now()}-${Math.floor(Math.random() * 1e6)}`;

test("10.2 generate two drafts, choose one, quote a paid final, accept, see its lineage name the draft", async ({ page }) => {
  test.setTimeout(120_000);
  await signUp(page, "Kai Frames", `gcweb-shot-${stamp}@studio.test`);
  const projectId = await newProject(page, `Frames ${stamp}`);
  const req = page.request;
  await openGateD(req, projectId);
  const shotId = await makeShot(req, projectId, "1A");
  await setModel(req, projectId, "keyframe_draft", "mock:image");
  await setModel(req, projectId, "keyframe_final", "mock:image", { mock_price_usd: 0.25 });

  await page.goto(`/p/${projectId}/shots/${shotId}`);
  const ws = page.getByTestId("shot-workspace");
  await expect(ws.getByRole("heading", { name: /1A · Mira waits/ })).toBeVisible();
  await expect(page.getByTestId("gate-closed")).toHaveCount(0);

  // prompt parts with their sources; a brand in the typed prompt draws a lint warning
  const parts = page.getByTestId("prompt-parts");
  await expect(parts.getByText(/rain-soaked bus stop/)).toBeVisible();
  await expect(parts.getByText("Shot prompt")).toBeVisible();
  const box = page.getByLabel("Keyframe prompt");
  await box.fill("Mira waits at a rain-soaked bus stop, shot on an ARRI Alexa");
  await expect(page.getByTestId("prompt-lint")).toContainText(/brand/i);
  await page.getByRole("button", { name: "Use the shot’s prompt" }).click();
  await expect(page.getByTestId("prompt-lint")).toHaveCount(0);

  // two free drafts run at once (no quote dialog)
  await page.getByLabel("How many drafts").selectOption("2");
  await page.getByRole("button", { name: "Get quote" }).click();
  await expect(page.getByText("Drafts queued.")).toBeVisible();
  const strip = page.getByTestId("keyframe-strip");
  await expect(strip.locator('[data-tier="draft"][data-state="ready"]')).toHaveCount(2, { timeout: 60_000 });
  await expect(page.getByTestId("keyframe-view").locator("img")).toBeVisible();

  // choose the second draft
  await strip.getByRole("listitem", { name: /^Draft 2/ }).click();
  await page.getByRole("button", { name: "Choose this draft" }).click();
  await expect(strip.getByRole("listitem", { name: /^Draft 2 \(chosen\)/ })).toBeVisible();

  // a paid final: the quote dialog shows the mock price and the budget; accept it
  await page.getByRole("button", { name: "Render final" }).click();
  const dialog = page.getByTestId("quote-dialog");
  await expect(dialog).toBeVisible();
  await expect(dialog.getByTestId("quote-total")).toHaveText("$0.25");
  await expect(dialog.getByTestId("quote-budget")).toContainText(/No budget is set/);
  await dialog.getByRole("button", { name: "Run for $0.25" }).click();
  await expect(dialog).toBeHidden();

  // the final arrives with its lineage naming the draft it came from
  await expect(strip.locator('[data-tier="final"][data-state="ready"]')).toHaveCount(1, { timeout: 60_000 });
  await strip.locator('[data-tier="final"]').click();
  const lineage = page.getByTestId("lineage");
  await expect(lineage.getByTestId("lineage-parent")).toHaveText("Draft 2");
  await expect(lineage).toContainText("mock:image");
  await expect(lineage).toContainText(/rain-soaked bus stop/);
  await page.screenshot({ path: "../../recordings/qa/gcweb/shot-workspace.png", fullPage: true });
});

test("10.2 a draft picked while the workspace is still loading stays in view, and its review box acts on it", async ({ page }) => {
  test.setTimeout(120_000);
  const pick = `${Date.now()}-${Math.floor(Math.random() * 1e6)}`;
  await signUp(page, "Kit Picker", `gcweb-pick-${pick}@studio.test`);
  const p = await projectWithDrafts(page, `Pick ${pick}`, 2);
  const [d1, d2] = p.keyframes;

  // Hold the shot's references back: the strip is up and clickable, the rest of the first load is not done.
  let release!: () => void;
  const held = new Promise<void>((r) => (release = r));
  await page.route(/\/api\/shots\/[^/]+\/references/, async (route) => {
    await held;
    await route.continue();
  });
  await page.goto(`/p/${p.projectId}/shots/${p.shotId}`);
  const strip = page.getByTestId("keyframe-strip");
  const draft1 = strip.getByRole("listitem", { name: /^Draft 1\b/ });
  await draft1.click(); // not the default: the default is the newest draft
  await expect(draft1).toHaveAttribute("aria-current", "true");

  // let the first load finish (the prompt preview asks once it has the presets set in the same step)
  const loaded = page.waitForRequest(/\/keyframes\/prompt/);
  release();
  await loaded;
  await expect(draft1).toHaveAttribute("aria-current", "true");
  await expect(strip.getByRole("listitem", { name: /^Draft 2\b/ })).not.toHaveAttribute("aria-current", "true");

  // the review box under the strip gives its verdict to the draft in view
  const posted = page.waitForRequest((r) => r.method() === "POST" && r.url().includes("/verdict"));
  await page.getByTestId("keyframe-review").getByRole("button", { name: "Approve", exact: true }).click();
  const url = (await posted).url();
  expect(url).toContain(`/review/keyframe/${d1.id}/verdict`);
  expect(url).not.toContain(d2.id);
  await expect(page.getByTestId("keyframe-review").getByTestId("current-verdict")).toContainText("approved");
});
