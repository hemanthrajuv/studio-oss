// SPDX-License-Identifier: AGPL-3.0-or-later
import { expect, test, type Page } from "@playwright/test";
import { newProject, signUp } from "./gen-helpers";
import { cannedReplies, evalSet, variantRun } from "./evals-helpers";
import { join } from "./review-helpers";

// evals-and-arena web (st-llweb): 4.5 Judges tab and /evals/label/[taskId].
// Same stack as evals-and-arena-web.spec.ts: API behind /api, a worker (pools llm, gen, render) with the fake model
// adapter (STUDIO_FAKE_REPLIES, copied from fixtures/llweb-replies.json). Only the mock provider makes pictures.

const stamp = `${Date.now()}-${Math.floor(Math.random() * 1e6)}`;
const mail = (who: string) => `ea-judges-${who}-${stamp}@studio.test`;

/** Waits until the Runs tab shows the variant run finished. */
async function runDone(page: Page, runId: string) {
  await page.goto("/evals");
  await expect(page.locator(`[data-testid="variant-run"][data-run="${runId}"]`)).toHaveAttribute("data-status", "done", { timeout: 150_000 });
}

test("4.5 a lead starts a label task on seeded outputs, labels three items by keyboard and sees the figures on the Judges tab", async ({ page }) => {
  test.setTimeout(300_000);
  cannedReplies();
  await signUp(page, "Lena Lead", mail("judges"));
  const projectId = await newProject(page, "Judge checks");
  const setId = await evalSet(page.request, "Lamp close-ups", 3);
  const runId = await variantRun(page.request, setId, projectId); // 6 scored outputs to sample from
  await runDone(page, runId);

  await page.goto("/evals?tab=judges");
  const judge = page.getByTestId("judge").filter({ hasText: "keyframe" }).first();
  await expect(judge).toBeVisible();
  await expect(judge).toHaveAttribute("data-status", "uncalibrated");
  await judge.getByRole("button", { name: "Label a sample" }).click();
  const task = page.getByTestId("judge-tasks").locator("li").first();
  // sampling is a job: the task opens once its sample is picked
  await expect(async () => {
    await page.reload();
    await page.getByTestId("judge").filter({ hasText: "keyframe" }).first().getByRole("button").first().click();
    await expect(task).toHaveAttribute("data-status", "open", { timeout: 2_000 });
  }).toPass({ timeout: 90_000 });
  await page.screenshot({ path: test.info().outputPath("judges.png"), fullPage: true });
  await task.getByRole("link", { name: "Label" }).click();

  await expect(page).toHaveURL(/\/evals\/label\//);
  for (let i = 0; i < 3; i++) {
    const item = page.getByTestId("label-item");
    await expect(item).toBeVisible();
    const first = await item.getAttribute("data-item");
    await expect(page.getByTestId("label-progress")).toContainText(`You have labelled ${i} of`);
    // blind: no score or other label on the page
    await expect(page.locator("body")).not.toContainText(/score|0\.\d\d/i);
    const n = await page.getByTestId("label-criteria").locator("li").count();
    for (let k = 1; k <= n; k++) await page.keyboard.press(String(k)); // every criterion passes…
    if (i === 1) await page.keyboard.press("1"); // …except the first on item 2: a second press fails it
    await expect(page.getByTestId("label-criteria").locator("li").first()).toHaveAttribute("data-mark", i === 1 ? "fail" : "pass");
    await page.keyboard.press(i === 1 ? "n" : "y");
    if (i === 0) await page.screenshot({ path: test.info().outputPath("label.png"), fullPage: true });
    await page.keyboard.press("Enter");
    // only now does the judge's verdict on this item show
    await expect(page.getByTestId("label-saved")).toContainText("The AI judge");
    await expect(page.getByTestId("label-progress")).toContainText(`You have labelled ${i + 1} of`);
    await page.keyboard.press("Enter");
    await expect(page.locator(`[data-testid="label-item"][data-item="${first}"]`)).toHaveCount(0);
  }

  await page.goto("/evals?tab=judges");
  const after = page.getByTestId("judge").filter({ hasText: "keyframe" }).first();
  await expect(after).toHaveAttribute("data-status", "provisional", { timeout: 30_000 });
  await expect(after.getByTestId("judge-agreement")).toContainText("%");
  await after.getByRole("button").first().click();
  await expect(page.getByTestId("judge-detail").getByTestId("judge-figures").first()).toContainText("3 labels");
  await page.screenshot({ path: test.info().outputPath("judges-after.png"), fullPage: true });
});

test("4.5 viewers: a reviewer reads the judges but cannot start a label task; a client sees no judges; a guest is sent to sign in", async ({
  page,
  browser,
  baseURL,
}) => {
  test.setTimeout(180_000);
  await signUp(page, "Jo Owner", mail("judges-viewers-owner"));
  await newProject(page, "Judge viewers");

  const rev = await join(page, browser, baseURL, "reviewer", "Rhea Reviewer", mail("judges-viewers-reviewer"));
  await rev.page.goto("/evals?tab=judges");
  await expect(rev.page.getByTestId("judges")).toBeVisible();
  await expect(rev.page.getByRole("button", { name: "Label a sample" })).toHaveCount(0);
  expect((await rev.page.request.get("/api/judges")).status()).toBe(200);
  await rev.ctx.close();

  const client = await join(page, browser, baseURL, "client", "Cleo Client", mail("judges-viewers-client"));
  await client.page.goto("/evals?tab=judges");
  await expect(client.page.getByText("Evals are for the production team.")).toBeVisible();
  expect((await client.page.request.get("/api/judges")).status()).toBe(403);
  await client.ctx.close();

  const gctx = await browser.newContext({ baseURL });
  const guest = await gctx.newPage();
  await guest.goto("/evals/label/00000000-0000-0000-0000-000000000000");
  await expect(guest).toHaveURL(/\/signin\?next=/);
  expect((await guest.request.get("/api/judges")).status()).toBe(401);
  await gctx.close();
});
