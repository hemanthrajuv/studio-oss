// SPDX-License-Identifier: AGPL-3.0-or-later
import { expect, test, type Page } from "@playwright/test";
import { newProject, signUp } from "./gen-helpers";
import { cannedReplies, evalSet, variantRun } from "./evals-helpers";
import { join } from "./review-helpers";

// evals-and-arena web (st-llweb): 5.5 the arena.
// Same stack as evals-and-arena-web.spec.ts: API behind /api, a worker (pools llm, gen, render) with the fake model
// adapter (STUDIO_FAKE_REPLIES, copied from fixtures/llweb-replies.json). Only the mock provider makes pictures.

const stamp = `${Date.now()}-${Math.floor(Math.random() * 1e6)}`;
const mail = (who: string) => `ea-arena-${who}-${stamp}@studio.test`;

/** Waits until the Runs tab shows the variant run finished. */
async function runDone(page: Page, runId: string) {
  await page.goto("/evals");
  await expect(page.locator(`[data-testid="variant-run"][data-run="${runId}"]`)).toHaveAttribute("data-status", "done", { timeout: 150_000 });
}

test("5.5 a pool from a mock eval run: five battles voted by keyboard, names only after each vote, a leaderboard with intervals", async ({ page }) => {
  test.setTimeout(300_000);
  cannedReplies();
  await signUp(page, "Ari Arena", mail("arena"));
  const projectId = await newProject(page, "Arena checks");
  const setId = await evalSet(page.request, "Five lamps", 5);
  const runId = await variantRun(page.request, setId, projectId);
  await runDone(page, runId);

  await page.locator(`[data-testid="variant-run"][data-run="${runId}"]`).getByTestId("compare-in-arena").click();
  await expect(page).toHaveURL(/\/arena\/vote\?pool=/);
  const poolId = new URL(page.url()).searchParams.get("pool")!;

  const keys = ["1", "2", "1", "1", "b"];
  for (let i = 0; i < keys.length; i++) {
    const battle = page.getByTestId("battle");
    await expect(battle).toBeVisible({ timeout: 60_000 });
    // blind before the vote: no model, version or variant name anywhere on the page
    await expect(page.locator("body")).not.toContainText(/mock:image|v\d+ on /i);
    await expect(page.getByTestId("reveal")).toHaveCount(0);
    if (i === 0) await page.screenshot({ path: test.info().outputPath("vote.png"), fullPage: true });
    await page.keyboard.press(keys[i]);
    if (keys[i] === "b") {
      await page.getByTestId("both-bad").getByRole("radio", { name: "Looks at the lens" }).click();
      await page.keyboard.press("Enter");
    }
    const reveal = page.getByTestId("reveal");
    await expect(reveal).toBeVisible();
    await expect(page.getByTestId("reveal-left")).not.toBeEmpty();
    await expect(page.getByTestId("tally")).toContainText("both bad");
    if (i === 0) await page.screenshot({ path: test.info().outputPath("reveal.png"), fullPage: true });
    await page.keyboard.press("Enter");
  }
  await expect(page.getByTestId("no-battles")).toBeVisible();

  // ratings come from a debounced job: wait until it has counted every vote, not only until rows exist
  await expect(async () => {
    await page.goto(`/arena/${poolId}`);
    await expect(page.getByTestId("rating")).toHaveCount(2, { timeout: 2_000 });
    await expect(page.getByTestId("pool-nums")).toContainText(/4\s*decisive votes/, { timeout: 2_000 });
    await expect(page.getByTestId("rating").first().locator("td").nth(4)).toHaveText("1", { timeout: 2_000 });
  }).toPass({ timeout: 90_000 });
  await expect(page.getByTestId("rating-interval").first()).toContainText(" to ");
  await expect(page.getByTestId("pool-nums")).toContainText("decisive votes from 1 person");
  await expect(page.getByTestId("left-win-rate")).toContainText("%");
  await expect(page.getByTestId("not-significant")).toBeVisible(); // 4 decisive votes from one person
  const both = await page.getByTestId("rating").locator("td").nth(4).textContent();
  expect(Number(both)).toBe(1);
  await page.screenshot({ path: test.info().outputPath("leaderboard.png"), fullPage: true });

  await page.goto("/arena");
  await expect(page.locator(`[data-testid="pool"][data-pool="${poolId}"]`).locator("td").nth(3)).toHaveText("0");
});

test("4.5 and 5.5 viewers: a reviewer votes but cannot start pools or label tasks; a client sees no Arena; a guest is sent to sign in", async ({
  page,
  browser,
  baseURL,
}) => {
  test.setTimeout(180_000);
  await signUp(page, "Oona Owner", mail("viewers-owner"));
  await newProject(page, "Arena viewers");
  await expect(page.getByRole("link", { name: "Arena", exact: true })).toBeVisible();

  const rev = await join(page, browser, baseURL, "reviewer", "Rhea Reviewer", mail("viewers-reviewer"));
  await rev.page.goto("/arena");
  await expect(rev.page.getByRole("link", { name: "Arena", exact: true })).toBeVisible();
  await expect(rev.page.getByRole("heading", { name: "Arena", exact: true })).toBeVisible();
  expect((await rev.page.request.get("/api/arena/pools")).status()).toBe(200);
  await rev.page.goto("/evals?tab=judges");
  await expect(rev.page.getByTestId("judges")).toBeVisible();
  await expect(rev.page.getByRole("button", { name: "Label a sample" })).toHaveCount(0);
  await rev.page.goto("/models");
  await expect(rev.page.getByTestId("model-card")).toBeVisible();
  await expect(rev.page.getByTestId("compare-models")).toHaveCount(0);
  await rev.ctx.close();

  const client = await join(page, browser, baseURL, "client", "Cleo Client", mail("viewers-client"));
  await client.page.goto("/");
  await expect(client.page.getByRole("link", { name: "Arena", exact: true })).toHaveCount(0);
  await client.page.goto("/arena");
  await expect(client.page.getByText("The arena is for the production team.")).toBeVisible();
  expect((await client.page.request.get("/api/arena/pools")).status()).toBe(403);
  expect((await client.page.request.get("/api/judges")).status()).toBe(403);
  await client.ctx.close();

  const gctx = await browser.newContext({ baseURL });
  const guest = await gctx.newPage();
  for (const path of ["/arena", "/evals/label/00000000-0000-0000-0000-000000000000"]) {
    await guest.goto(path);
    await expect(guest).toHaveURL(/\/signin\?next=/);
  }
  expect((await guest.request.get("/api/arena/pools")).status()).toBe(401);
  await gctx.close();
});
