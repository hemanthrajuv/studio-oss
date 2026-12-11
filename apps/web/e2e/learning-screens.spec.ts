// SPDX-License-Identifier: AGPL-3.0-or-later
import { expect, test, type Page } from "@playwright/test";
import { csrf, signUp } from "./gen-helpers";
import { join, py } from "./review-helpers";

// learning-loop web: 2.6 the pack entry page (opened from a craft-index search) and 4.4 the prompt library
// (screen 10). Needs the API behind /api; nothing here calls a model. Seeding a won eval run uses `py`, so
// E2E_API_DIR must point at the API checkout the server runs, with STUDIO_ENV=test and the same database.
// Guests (signed out) are sent to sign in; clients see the craft index but never the prompt library.

const stamp = `${Date.now()}-${Math.floor(Math.random() * 1e6)}`;
const mail = (who: string) => `lsweb-${who}-${stamp}@studio.test`;

test("2.6 a member searches the craft index for gaze and opens the entry with its pack, licence and sources; a guest must sign in", async ({
  page,
  browser,
  baseURL,
}) => {
  await signUp(page, "Paula Owner", mail("packs-owner"));
  await page.goto("/packs");
  await expect(page.getByRole("heading", { name: "Craft index" })).toBeVisible();
  await expect(page.getByTestId("packs")).toContainText("composition-rubric");

  await page.getByLabel("Search the craft index").fill("gaze");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page).toHaveURL(/\/packs\?q=gaze$/);
  const hits = page.getByTestId("craft-hits");
  await expect(hits.getByRole("link", { name: /Keyframe basics/ })).toBeVisible();
  await hits.getByRole("link", { name: /Keyframe basics/ }).click();

  await expect(page).toHaveURL(/\/packs\/composition-rubric\/keyframe-basics$/);
  await expect(page.getByRole("heading", { name: "Keyframe basics" })).toBeVisible();
  await expect(page.getByTestId("entry-pack")).toContainText("composition-rubric");
  await expect(page.getByTestId("entry-licence")).toHaveText("CC-BY-4.0");
  await expect(page.getByTestId("entry-body")).toContainText(/Gaze/);
  await expect(page.getByTestId("entry-sources").getByRole("link", { name: /Fourth wall/ })).toHaveAttribute("href", /wikipedia\.org/);
  await page.screenshot({ path: test.info().outputPath("pack-entry.png"), fullPage: true });

  // a missing entry says so
  await page.goto("/packs/composition-rubric/no-such-entry");
  await expect(page.getByText("This entry is not in any installed pack.")).toBeVisible();

  // a client of the workspace may read the craft index too (it is shipped advice, not company data)
  const client = await join(page, browser, baseURL, "client", "Cleo Client", mail("packs-client"));
  await client.page.goto("/packs/composition-rubric/keyframe-basics");
  await expect(client.page.getByRole("heading", { name: "Keyframe basics" })).toBeVisible();
  await client.ctx.close();

  // a guest with no session is sent to sign in, and sees no entry text
  const gctx = await browser.newContext({ baseURL });
  const guest = await gctx.newPage();
  await guest.goto("/packs/composition-rubric/keyframe-basics");
  await expect(guest).toHaveURL(/\/signin\?next=/);
  await expect(guest.getByText("Nobody looks into the lens")).toHaveCount(0);
  expect((await guest.request.get("/api/packs/composition-rubric/entries/keyframe-basics")).status()).toBe(401);
  await gctx.close();
});

/** The library's live rubric version and the company id, for seeding an eval run the evals screen will make later. */
function seedWonRun(companyId: string, key: string, candidateId: string, liveId: string): string {
  return py(`
import uuid
from sqlalchemy import text
from studio import library
from studio.db import owner_session
lib = library.current()
rv = next(v for v in lib.rubric_versions_of("keyframe-basics") if v.status == "live")
with owner_session() as s:
    cid = "${companyId}"
    s.execute(text("select set_config('app.company_id', :c, true)"), {"c": str(cid)})
    s.execute(text("insert into eval_runs (id, company_id, prompt_key, candidate_version_id, live_version_id, rubric_version_id, eval_set_ref, status, candidate_mean, live_mean, candidate_passed, live_passed, cases, won, finished_at) values (:id, :c, :k, :cand, :live, :rv, 'lib:e2e', 'done', 0.86, 0.71, 9, 7, 10, true, now())"),
              {"id": str(uuid.uuid4()), "c": str(cid), "k": "${key}", "cand": "${candidateId}", "live": "${liveId}", "rv": rv.id})
    s.commit()
    print("ok")
`)
    .split("\n")
    .pop()!;
}

async function versionIds(page: Page, key: string) {
  const d = await (await page.request.get(`/api/prompts/${key}`)).json();
  return { live: d.live.id as string, candidate: (d.versions as { id: string; status: string }[]).find((v) => v.status === "candidate")?.id };
}

test("4.4 the owner edits a prompt into a candidate; Make live is refused until a winning eval exists; then live and roll back; viewers and clients see what they may", async ({
  page,
  browser,
  baseURL,
}) => {
  const ownerMail = mail("lib-owner");
  await signUp(page, "Lena Owner", ownerMail);
  await expect(page.getByRole("navigation", { name: "Sections" }).getByRole("link", { name: "Prompt library" })).toBeVisible();
  await page.getByRole("navigation", { name: "Sections" }).getByRole("link", { name: "Prompt library" }).click();
  await expect(page).toHaveURL(/\/prompts$/);
  await expect(page.getByRole("heading", { name: "Prompt library" })).toBeVisible();

  // filter by scenario: only the two-shot prompt stays
  const list = page.getByTestId("prompt-list");
  await expect(list.locator("[data-prompt='keyframe.still']")).toBeVisible();
  await page.getByRole("group", { name: "Scenario" }).getByRole("button", { name: "dialogue two shot" }).click();
  await expect(list.locator("[data-prompt='keyframe.two-shot']")).toBeVisible();
  await expect(list.locator("[data-prompt='keyframe.still']")).toHaveCount(0);
  await page.getByRole("group", { name: "Scenario" }).getByRole("button", { name: "All scenarios" }).click();

  await list.locator("[data-prompt='keyframe.still']").getByRole("link").click();
  await expect(page).toHaveURL(/\/prompts\/keyframe\.still$/);
  const pp = page.getByTestId("prompt-page");
  await expect(pp.getByText("Keyframe still (image models) · v1")).toBeVisible();
  await expect(pp.locator("[data-version='1']")).toContainText("live");

  // edit the text: a candidate appears, the live version is unchanged
  const before = await pp.getByTestId("version-text").innerText();
  await pp.getByRole("button", { name: "Edit as a new version" }).click();
  const form = pp.getByTestId("new-version");
  await form.getByLabel("New version from v1").fill(`${before}\nNobody looks into the lens.`);
  await form.getByLabel("Why").fill("Three rejections for looking at the lens");
  await form.getByRole("button", { name: "Save as candidate" }).click();
  await expect(page.getByText("v1.1 saved as a candidate. v1 stays live.")).toBeVisible();
  await expect(pp.locator("[data-version='1.1']")).toContainText("test");
  await expect(pp.locator("[data-version='1.1']")).toHaveAttribute("aria-current", "true");
  await expect(pp.getByTestId("version-why")).toHaveText("Three rejections for looking at the lens");
  await expect(pp.getByTestId("version-diff")).toContainText("+Nobody looks into the lens.");
  await expect(pp.locator("[data-version='1']")).toContainText("live");
  await page.screenshot({ path: test.info().outputPath("prompt-candidate.png"), fullPage: true });

  // the list shows it as a candidate to test
  await page.goto("/prompts");
  await expect(page.getByTestId("prompt-list").locator("[data-prompt='keyframe.still']")).toContainText("v1.1 to test");
  await page.getByTestId("prompt-list").locator("[data-prompt='keyframe.still']").getByRole("link").click();

  // Make live without a winning eval: refused with the eval message, nothing changes
  await pp.getByRole("button", { name: "Make v1.1 live" }).click();
  await expect(pp.getByTestId("prompt-refusal")).toContainText("No winning eval run");
  await page.screenshot({ path: test.info().outputPath("prompt-refused.png"), fullPage: true });
  await expect(pp.locator("[data-version='1']")).toContainText("live");

  // a won eval run on the current rubric (the evals screen makes these; seeded here) → Make live works
  const ids = await versionIds(page, "keyframe.still");
  const me = await (await page.request.get("/api/auth/me")).json();
  const companyId = (me.orgs as { company_id: string; active: boolean }[]).find((o) => o.active)!.company_id;
  expect(seedWonRun(companyId, "keyframe.still", ids.candidate!, ids.live)).toBe("ok");
  await page.reload();
  await expect(pp.locator("[data-version='1.1']")).toHaveAttribute("aria-current", "true");
  await expect(pp.getByTestId("version-nums")).toContainText("0.86");
  await pp.getByRole("button", { name: "Make v1.1 live" }).click();
  // evals-and-arena 4.4: the seeded run's judge is not calibrated, so the owner accepts that first
  await expect(page.getByTestId("uncalibrated-ack")).toContainText("is not calibrated");
  await page.getByRole("button", { name: "Accept the uncalibrated judge and make v1.1 live" }).click();
  await expect(page.getByText("v1.1 is live. The version before it is kept for roll back.")).toBeVisible();
  await expect(pp.locator("[data-version='1.1']")).toContainText("live");
  await expect(pp.getByTestId("prompt-history")).toContainText("v1.1 made live, replacing v1");

  // roll back: v1 is live again without an eval
  await pp.getByRole("button", { name: "Roll back" }).click();
  await expect(page.getByText("Rolled back: v1 is live again.")).toBeVisible();
  await expect(pp.locator("[data-version='1']")).toContainText("live");
  await expect(pp.getByTestId("prompt-history")).toContainText("Rolled back to v1 from v1.1");

  // a reviewer reads the library but has no edit, eval or promote buttons
  const rev = await join(page, browser, baseURL, "reviewer", "Remy Reviewer", mail("lib-reviewer"));
  await rev.page.goto("/prompts/keyframe.still");
  await expect(rev.page.getByTestId("prompt-page").getByText("Keyframe still (image models) · v1")).toBeVisible();
  await rev.page.getByTestId("prompt-page").locator("[data-version='1.1']").click();
  await expect(rev.page.getByTestId("version-why")).toHaveText("Three rejections for looking at the lens");
  for (const name of ["Make v1.1 live", "Run eval", "Edit as a new version", "Roll back"]) {
    await expect(rev.page.getByRole("button", { name })).toHaveCount(0);
  }
  await rev.ctx.close();

  // a client has no Prompt library in the navigation, and the page says it is for the team
  const client = await join(page, browser, baseURL, "client", "Cleo Client", mail("lib-client"));
  await client.page.goto("/");
  await expect(client.page.getByRole("navigation", { name: "Sections" })).toBeVisible();
  await expect(client.page.getByRole("navigation", { name: "Sections" }).getByRole("link", { name: "Prompt library" })).toHaveCount(0);
  await client.page.goto("/prompts/keyframe.still");
  await expect(client.page.getByText("The prompt library is for the production team.")).toBeVisible();
  await expect(client.page.getByTestId("version-text")).toHaveCount(0);
  await client.ctx.close();

  // a guest is sent to sign in; the API refuses them
  const gctx = await browser.newContext({ baseURL });
  const guest = await gctx.newPage();
  await guest.goto("/prompts");
  await expect(guest).toHaveURL(/\/signin\?next=/);
  expect((await guest.request.get("/api/prompts")).status()).toBe(401);
  await gctx.close();

  // the owner's own request still carries CSRF; nothing left half-done
  expect((await page.request.get("/api/prompts/keyframe.still", { headers: await csrf(page.request) })).ok()).toBeTruthy();
});
