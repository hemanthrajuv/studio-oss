// SPDX-License-Identifier: AGPL-3.0-or-later
import { expect, test } from "@playwright/test";
import { apiSession, client, createProject, png, signIn, signup, withApprovedBreakdown, withApprovedScript, type Account } from "./prepro-helpers";

// 8.2 Cards (preproduction-and-references): set up the cards from the approved breakdown, draft a
// location card with the fake model and approve it. Approval starts research; the canned research reply
// points its pictures at loopback, which safe fetch refuses, and proposes one fact. The two proposed
// pictures the test reviews are staged through the API (uploaded, then set back to proposed), because
// safe fetch never fetches from the test machine. Keep one, skip the other: Gate D updates.

test.describe.configure({ mode: "serial", timeout: 180_000 });

let acct: Account;
let pid = "";

test.beforeAll(async ({ request }) => {
  acct = await signup(request, "cards");
  const c = client(request, acct);
  pid = await createProject(c, "The Lamp");
  await withApprovedScript(c, pid);
  await withApprovedBreakdown(c, pid);
});

test("8.2 cards: set up, draft and approve a location card, keep one picture and skip another, Gate D updates", async ({ page, request }, info) => {
  await signIn(page, acct.email);
  await page.goto(`/p/${pid}`);
  await page.getByRole("navigation", { name: "Project" }).getByRole("link", { name: "Pre-production" }).click();
  const cp = page.getByTestId("cards-page");
  await expect(cp.getByText("No cards yet.")).toBeVisible();
  await cp.getByRole("button", { name: "Set up the cards" }).click();
  await expect(cp.getByRole("region", { name: "Locations" }).getByRole("listitem").first()).toBeVisible();
  await expect(cp.getByRole("region", { name: "Scenes" }).getByRole("listitem")).toHaveCount(2);

  const loc = cp.getByRole("region", { name: "Locations" }).getByRole("listitem").first();
  const title = (await loc.getByRole("link").textContent())!;
  await loc.getByRole("link").click();
  const card = page.getByTestId("card-page");
  await expect(card.getByText(title).first()).toBeVisible();
  await card.getByRole("button", { name: /^Draft the card · / }).click();
  await expect(card.locator(".page-head")).toContainText("version 1", { timeout: 60_000 });
  await card.getByRole("button", { name: "Approve version 1" }).click();
  await expect(card.getByTestId("card-approved")).toBeVisible();
  await expect(card.getByTestId("card-status")).toHaveText("approved");

  // research ran on approval: links refused, one fact proposed
  const refs = card.getByTestId("references-panel");
  await expect(refs.getByTestId("research-state")).toContainText("found 0 pictures", { timeout: 60_000 });
  await expect(refs.getByText("2 links refused")).toBeVisible();
  await expect(refs.getByRole("list", { name: "Research facts" })).toContainText("brass tally number");

  // two proposed pictures for this location
  const c = client(request, await apiSession(request, acct.email));
  const cards = await c.get(`/projects/${pid}/cards`);
  const assetId = (cards.cards as { title: string; kind: string; asset_id: string }[]).find((x) => x.kind === "location" && x.title === title)!.asset_id;
  for (const [i, name] of ["Lamp room", "Pit gate"].entries()) {
    const m = await c.upload(`/projects/${pid}/assets`, `ref-${i}.png`, "image/png", png(20 + i));
    const r = await c.post(`/projects/${pid}/references`, { origin: "upload", media_id: m.id, asset_id: assetId, title: name }, 201);
    await c.patch(`/references/${r.id}`, { status: "proposed" });
  }
  await page.reload();
  const gate = card.getByTestId("gate-d");
  await expect(gate).toContainText("3 findings to review");
  await expect(gate).toContainText(`${title} has no kept picture`);

  await refs.getByRole("button", { name: "Keep Lamp room" }).click();
  await expect(refs.locator('[data-ref="Lamp room"]')).toHaveAttribute("data-status", "kept");
  await refs.getByRole("button", { name: "Skip Pit gate" }).click();
  await expect(refs.locator('[data-ref="Pit gate"]')).toHaveCount(0); // skipped pictures fold away
  await expect(refs.getByRole("button", { name: "Show 1 skipped" })).toBeVisible();

  await expect(gate).toContainText("1 finding to review");
  await expect(gate).not.toContainText(`${title} has no kept picture`);
  const g = await c.get(`/projects/${pid}/gates/references`);
  expect(g.pictures_to_review).toBe(0);
  expect(g.facts_to_review).toBe(1);
  expect((g.missing as { name: string }[]).map((x) => x.name)).not.toContain(title);

  // keeping the fact clears this asset's findings
  await refs.getByRole("list", { name: "Research facts" }).getByRole("button", { name: "Keep" }).click();
  await expect(gate).not.toContainText("to review");
  await refs.scrollIntoViewIfNeeded();
  await page.screenshot({ path: info.outputPath("card-references.png"), fullPage: true });
});
