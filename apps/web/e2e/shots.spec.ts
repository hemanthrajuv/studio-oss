// SPDX-License-Identifier: AGPL-3.0-or-later
import { expect, test, type Locator, type Page } from "@playwright/test";
import { client, createProject, png, signIn, signup, withApprovedBreakdown, withApprovedSceneCard, withApprovedScript, type Account } from "./prepro-helpers";

// 8.4 Shots table and Storyboard (preproduction-and-references). The fixture breakdown's scene 1 has
// beats 1A, 1B and 1C, so its approved scene card makes shots 1A, 1B and 1C (codes follow the beat ids;
// the task's "12C" is this fixture's 1C). Drag 1C first on the storyboard, reload: the order is kept.

test.describe.configure({ mode: "serial", timeout: 180_000 });

let acct: Account;
let pid = "";

test.beforeAll(async ({ request }) => {
  acct = await signup(request, "shots");
  const c = client(request, acct);
  pid = await createProject(c, "The Lamp");
  await withApprovedScript(c, pid);
  await withApprovedBreakdown(c, pid);
  await withApprovedSceneCard(c, pid, "1");
});

const codes = (cards: Locator) => cards.locator(".sb-card").evaluateAll((els) => els.map((e) => e.getAttribute("data-shot")));

async function drag(page: Page, from: Locator, to: Locator) {
  const a = (await from.boundingBox())!;
  const b = (await to.boundingBox())!;
  await page.mouse.move(a.x + a.width / 2, a.y + a.height / 2);
  await page.mouse.down();
  await page.mouse.move(a.x + a.width / 2 + 6, a.y + a.height / 2, { steps: 3 });
  await page.mouse.move(b.x + b.width / 4, b.y + b.height / 2, { steps: 15 });
  await page.mouse.up();
}

test("8.4 shots from a scene card, drag 1C first on the storyboard, reload, order kept", async ({ page }, info) => {
  await signIn(page, acct.email);
  await page.goto(`/p/${pid}`);
  await page.getByRole("navigation", { name: "Project" }).getByRole("link", { name: "Shots", exact: true }).click();
  const sp = page.getByTestId("shots-page");
  await expect(sp.getByText("No shots yet.")).toBeVisible();

  await sp.getByRole("button", { name: "Create shots from the scene cards" }).click();
  const table = sp.getByTestId("shots-table");
  await expect(table.locator("tr[data-shot]")).toHaveCount(3);
  await expect(table.locator("tr[data-shot]").first()).toHaveAttribute("data-shot", "1A");
  await expect(table.getByText("INT. KITCHEN - NIGHT")).toBeVisible();
  await expect(sp.getByText(/Waiting for an approved card/)).toBeVisible();
  // every row has a complexity band and links to the shot workspace
  await expect(table.locator("tr[data-shot] .band")).toHaveCount(3);
  await expect(table.locator('tr[data-shot="1B"] a')).toHaveAttribute("href", /\/p\/.+\/shots\/.+/);

  // edit a shot in the side panel: the change is kept in its history
  await table.locator('tr[data-shot="1B"]').click();
  const panel = sp.getByTestId("shot-panel");
  await panel.getByLabel("Size").fill("close-up");
  await panel.getByRole("button", { name: "Save" }).click();
  await expect(table.locator('tr[data-shot="1B"]')).toContainText("close-up");
  await panel.getByRole("button", { name: "Show history" }).click();
  await expect(panel.getByRole("list", { name: "History" })).toContainText("size");

  await page.screenshot({ path: info.outputPath("shots.png") });

  // the storyboard: three cards in film order
  await page.getByRole("navigation", { name: "Project" }).getByRole("link", { name: "Storyboard" }).click();
  const sb = page.getByTestId("storyboard-page");
  const cards = sb.locator('[data-scene="1"]').getByTestId("sb-cards");
  await expect(cards.locator(".sb-card")).toHaveCount(3);
  expect(await codes(cards)).toEqual(["1A", "1B", "1C"]);

  // a sketch in 1A's empty slot becomes its board frame
  await cards.getByLabel("Board frame for 1A").setInputFiles({ name: "sketch.png", mimeType: "image/png", buffer: png(7) });
  await expect(cards.locator('[data-shot="1A"] .slot')).toHaveAttribute("data-slot", "board_frame");
  await expect(cards.locator('[data-shot="1A"] .slot img')).toBeVisible();

  // drag 1C before 1A
  await drag(page, sb.getByRole("button", { name: "Move shot 1C" }), cards.locator('[data-shot="1A"]'));
  await expect.poll(() => codes(cards)).toEqual(["1C", "1A", "1B"]);

  await page.reload();
  await expect(cards.locator(".sb-card")).toHaveCount(3);
  await page.screenshot({ path: info.outputPath("storyboard.png") });
  expect(await codes(cards)).toEqual(["1C", "1A", "1B"]);
  // codes never change, and each moved shot has a reorder revision
  const c = client(page.request, acct);
  const shots = (await c.get(`/projects/${pid}/shots`)) as { id: string; code: string }[];
  expect(shots.map((s) => s.code)).toEqual(["1C", "1A", "1B"]);
  const revs = (await c.get(`/shots/${shots[0].id}/revisions`)) as { reason: string }[];
  expect(revs.map((r) => r.reason)).toContain("reorder");
});
