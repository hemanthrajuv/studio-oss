// SPDX-License-Identifier: AGPL-3.0-or-later
import { expect, test } from "@playwright/test";
import { client, createProject, JOB, signIn, signup, withApprovedScript, type Account } from "./prepro-helpers";

// 8.1 Breakdown (preproduction-and-references). Needs the API and a worker with the fake model and
// e2e/fixtures/preproduction-replies.json (see prepro-helpers.ts). The canned breakdown names the mother
// "MOM" on every run, so a kept rename proves hand corrections survive a re-run.

test.describe.configure({ mode: "serial", timeout: 240_000 });

let acct: Account;
let projectId = "";

test.beforeAll(async ({ request }) => {
  acct = await signup(request, "breakdown");
  const c = client(request, acct);
  projectId = await createProject(c, "The Lamp");
  await withApprovedScript(c, projectId);
});

test("8.1 run a breakdown, rename a character, run again, the name is kept", async ({ page }) => {
  await signIn(page, acct.email);
  await page.goto(`/p/${projectId}/breakdown`);
  const bp = page.getByTestId("breakdown-page");

  // the rail links the stage by its name
  await expect(page.getByRole("navigation", { name: "Project" }).getByRole("link", { name: "Breakdown" })).toHaveAttribute("aria-current", "page");

  // run (the quote is shown first; the fake model is included)
  await bp.getByRole("button", { name: /Break down the script · included/ }).click();
  const board = bp.getByTestId("stripboard");
  await expect(board).toContainText("INT. KITCHEN - NIGHT", { timeout: JOB });
  await expect(bp.locator(".page-head")).toContainText("Breakdown, version 1");

  // budgets: the model's numbers with the server's counts beside them
  const budgets = bp.getByTestId("budgets");
  await expect(budgets.locator('[data-budget="tracked faces"] b')).toHaveText("1");
  await expect(budgets.locator('[data-budget="tracked faces"] .counted')).toHaveText("counted: 1");
  await expect(bp.getByTestId("audit")).toContainText("1C and 2A both carry the lamp ritual");

  // open a scene's beats, open a beat, see the script lines it came from
  await board.locator('[data-scene="1"] .strip').click();
  await board.locator('tr[data-beat="1A"]').click();
  const panel = bp.getByTestId("element-panel");
  await expect(panel).toContainText("Beat 1A");
  await panel.getByRole("button", { name: /Open lines 5/ }).click();
  await expect(panel.getByTestId("script-lines")).toContainText("SAFETY LAMP");

  // rename MOM to Nell: a new version by you
  await bp.getByTestId("list-character").getByRole("button", { name: /^MOM/ }).click();
  await expect(panel).toContainText("Character MOM");
  await panel.getByLabel("Name").fill("Nell");
  await panel.getByRole("button", { name: "Save" }).click();
  await expect(bp.locator(".page-head")).toContainText("Breakdown, version 2");
  await expect(bp.locator(".page-head")).toContainText("by you");
  const cast = bp.getByTestId("list-character");
  await expect(cast.getByRole("button", { name: /^Nell/ })).toBeVisible();

  // run again: the model still says MOM, the breakdown keeps Nell
  await bp.getByRole("button", { name: /Run the breakdown again · included/ }).click();
  await expect(bp.locator(".page-head")).toContainText("Breakdown, version 3", { timeout: JOB });
  await expect(bp.locator(".page-head")).toContainText("model");
  await expect(cast.getByRole("button", { name: /^Nell/ })).toBeVisible();
  await expect(cast.getByRole("button", { name: /^MOM/ })).toHaveCount(0);

  // after a reload too, and the versions list has all three
  await page.reload();
  await expect(bp.getByTestId("list-character").getByRole("button", { name: /^Nell/ })).toBeVisible();
  await expect(bp.getByRole("list", { name: "Versions" }).getByRole("listitem")).toHaveCount(3);

  // Gate C: tick every box, approve and pass
  const gate = bp.getByTestId("gate-breakdown");
  const boxes = gate.getByRole("checkbox");
  await expect(boxes.first()).toBeVisible();
  const n = await boxes.count();
  for (let i = 0; i < n; i++) {
    await boxes.nth(i).check();
    await expect(boxes.nth(i)).toBeChecked();
  }
  await bp.getByRole("button", { name: "Approve and pass Gate C" }).click();
  await expect(bp.getByTestId("approved-stamp")).toBeVisible();
});
