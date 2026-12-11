// SPDX-License-Identifier: AGPL-3.0-or-later
import { readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { evalSet, KEY } from "./evals-helpers";
import { csrf, newProject, signUp } from "./gen-helpers";
import { addToProject, join, mail, py } from "./review-helpers";

// evals-and-arena 7.1, the Playwright half (st-llweb). The whole path in the browser on the mock provider (pictures)
// and the fake adapter (judge): a candidate against live in an eval run that ties, so the eval alone cannot promote;
// a blind arena pool on that run; three people vote every battle by keyboard; the leaderboard shows a significant
// win over live; "Make live" promotes on that arena evidence. The arena win needs no uncalibrated-judge
// acknowledgement (no AI judge decided it); the eval-win path that does is in learning-loop-web.spec.ts test 1. No real model is
// called: STUDIO_ENV=test forces the fake adapter and every image comes from mock:image.
//
// Which side shows the candidate is a keyed hash per battle and voter (arena.service.shown_left), unguessable from
// the page; the test reads it from the API's database the way st-ea1's pytest does, then votes through the UI.

const CASES = 10; // 10 battles x 3 voters = 30 decisive votes, the default significance bar (30 votes, 3 people)
const CANDIDATE =
  "{{style}}. {{framing}}. {{subject}} {{action}}, eyes on {{gaze}}, never into the lens. {{setting}}. {{light}}.";

/** The fake judge scores every output alike, so the eval run ties and only the arena can show a winner. */
function tiedJudge() {
  const to = process.env.E2E_FAKE_REPLIES || path.resolve(__dirname, "../../../recordings/llweb-fake-replies.json");
  const replies = JSON.parse(readFileSync(path.resolve(__dirname, "fixtures", "llweb-replies.json"), "utf8"));
  delete replies["evals.score"].when;
  writeFileSync(to, JSON.stringify(replies));
}

/** For one voter: the key (1 left, 2 right) that picks the candidate in each battle of the pool. */
function candidateKeys(poolId: string, voterId: string, candidateId: string): Record<string, string> {
  const out = py(`
import json
from sqlalchemy import text
from studio.arena import service
from studio.db import owner_engine
with owner_engine().connect() as c:
    rows = c.execute(text("select b.id, ca.ref_id as a_ref from arena_battles b join arena_contenders ca on ca.id = b.a_contender_id where b.pool_id = :p"), {"p": "${poolId}"}).all()
keys = {}
for bid, a_ref in rows:
    a_is_candidate = a_ref == "${candidateId}"
    left_is_a = service.shown_left(bid, "${voterId}") == "a"
    keys[str(bid)] = "1" if left_is_a == a_is_candidate else "2"
print(json.dumps(keys))
`);
  return JSON.parse(out.split("\n").pop()!);
}

/** Vote every battle of the pool for the candidate, by keyboard, and check each reveal names it as the pick. */
async function voteAll(page: Page, poolId: string, keys: Record<string, string>) {
  await page.goto(`/arena/vote?pool=${poolId}`);
  for (let i = 0; i < CASES; i++) {
    const battle = page.getByTestId("battle");
    await expect(battle).toBeVisible({ timeout: 60_000 });
    const id = (await battle.getAttribute("data-battle"))!;
    await expect(page.locator("body")).not.toContainText("(candidate)"); // blind until the vote
    await page.keyboard.press(keys[id]);
    const side = keys[id] === "1" ? "left" : "right";
    await expect(page.getByTestId(`reveal-${side}`)).toContainText("(candidate)");
    await page.keyboard.press("Enter");
  }
  await expect(page.getByTestId("no-battles")).toBeVisible();
}

test("7.1 candidate vs live: a tied eval run, a blind pool voted by three people, a significant win, promotion on the arena evidence", async ({
  page,
  browser,
  baseURL,
}) => {
  test.setTimeout(600_000);
  tiedJudge();
  await signUp(page, "Ola Owner", mail("e2e71-owner"));
  const projectId = await newProject(page, "Arena to live");
  const ownerId = (await (await page.request.get("/api/auth/me")).json()).user.id as string;

  // a candidate (v1.1) against the live version, ten cases on the mock provider
  const v = await page.request.post(`/api/prompts/${KEY}/versions`, {
    headers: await csrf(page.request),
    data: { text: CANDIDATE, why: "Keep her eyes off the lens." },
  });
  expect(v.ok(), await v.text()).toBeTruthy();
  const cand = (await v.json()).id as string;
  const setId = await evalSet(page.request, "Lens, ten cases", CASES);
  const q = await page.request.post("/api/evals/quote", {
    headers: await csrf(page.request),
    data: { prompt_key: KEY, candidate_version_id: cand, eval_set: setId, project_id: projectId, model_id: "mock:image" },
  });
  expect(q.ok(), await q.text()).toBeTruthy();
  const quote = await q.json();
  expect(new Set(quote.items.map((i: { model_id: string }) => i.model_id))).toEqual(new Set(["mock:image"]));
  const r = await page.request.post("/api/evals/runs", { headers: await csrf(page.request), data: { quote_id: quote.quote_id } });
  expect(r.ok(), await r.text()).toBeTruthy();
  const runId = (await r.json()).id as string;

  await page.goto("/evals");
  const card = page.locator(`[data-testid="eval-run"][data-run="${runId}"]`);
  await expect(card).toHaveAttribute("data-status", "done", { timeout: 240_000 });
  await expect(card.getByTestId("run-won")).toHaveCount(0); // a tie: the eval alone does not promote

  // the eval is not enough: promotion is refused before the arena
  await page.goto(`/prompts/${KEY}?v=${cand}`);
  const refused = page.waitForResponse((res) => res.url().includes(`/versions/${cand}/promote`));
  await page.getByRole("button", { name: /^Make v[\d.]+ live$/ }).click();
  const no = await refused;
  expect(no.status()).toBe(409);
  expect((await no.json()).error).toBe("eval_required");
  await expect(page.getByTestId("prompt-refusal")).toBeVisible();
  await expect(page.getByTestId("uncalibrated-ack")).toHaveCount(0);

  // a blind pool on the run, from the run card
  await page.goto("/evals");
  await card.getByTestId("compare-in-arena").click();
  await expect(page).toHaveURL(/\/arena\/vote\?pool=/);
  const poolId = new URL(page.url()).searchParams.get("pool")!;
  await expect(page.getByTestId("battle")).toBeVisible({ timeout: 120_000 });

  // three people vote every battle for the candidate
  await voteAll(page, poolId, candidateKeys(poolId, ownerId, cand));
  for (const [role, name] of [
    ["director", "Dee Rector"],
    ["artist", "Ari Tist"],
  ]) {
    const who = await join(page, browser, baseURL, role, name, mail(`e2e71-${role}`));
    await addToProject(page, projectId, who.userId, role);
    await voteAll(who.page, poolId, candidateKeys(poolId, who.userId, cand));
    await who.ctx.close();
  }

  // the board: 30 decisive votes from 3 people, the candidate first and significantly ahead of live
  await expect(async () => {
    await page.goto(`/arena/${poolId}`);
    await expect(page.getByTestId("significant")).toBeVisible({ timeout: 2_000 });
  }).toPass({ timeout: 120_000 });
  await expect(page.getByTestId("pool-nums")).toContainText("decisive votes from 3 people");
  const top = page.getByTestId("rating").first();
  await expect(top).toContainText("(candidate)");
  await expect(top).toContainText("beats live");
  await expect(top.getByTestId("rating-interval")).toContainText(" to ");

  // promote from the board on the arena evidence: people decided, not the AI judge, so no uncalibrated-judge
  // acknowledgement is asked (the eval-win path asks for it; learning-loop-web.spec.ts test 1 covers that)
  await top.getByRole("link", { name: "Promote" }).click();
  await expect(page).toHaveURL(new RegExp(`/prompts/${KEY.replace(".", "\\.")}\\?v=${cand}`));
  const yes = page.waitForResponse((res) => res.url().includes(`/versions/${cand}/promote`));
  await page.getByRole("button", { name: /^Make v[\d.]+ live$/ }).click();
  expect((await yes).status()).toBe(200);
  await expect(page.getByTestId("uncalibrated-ack")).toHaveCount(0);
  await expect(page.getByText(/v[\d.]+ is live\./)).toBeVisible();
  const p = await (await page.request.get(`/api/prompts/${KEY}`)).json();
  expect(p.live.id).toBe(cand);
});
