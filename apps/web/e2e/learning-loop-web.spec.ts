// SPDX-License-Identifier: AGPL-3.0-or-later
import { copyFileSync } from "node:fs";
import path from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { csrf, signUp, startDrafts } from "./gen-helpers";
import { join, projectWithDrafts, projectWithTakes, py, readyKeyframes, verdict } from "./review-helpers";

// learning-loop web (st-llweb): 3.4 traces, 5.3 feedback, 6.6 evals, 7.2 model picks, plus the take page's
// "Open the full trace", "Model pick for this shot" and "Save as test case".
// Needs the API behind /api and a worker (pools llm, gen, render) with the fake model adapter reading
//   STUDIO_FAKE_REPLIES=<repo>/recordings/llweb-fake-replies.json   (tests copy fixtures/llweb-replies.json there)
// E2E_API_DIR must point at the API checkout the server runs (seeding prompt versions on keyframes uses `py`).
// Only mock providers make pictures and clips; no paid provider and no language model is called.

const stamp = `${Date.now()}-${Math.floor(Math.random() * 1e6)}`;
const mail = (who: string) => `llweb-${who}-${stamp}@studio.test`;
const KEY = "keyframe.still";
const VARS = { style: "Photoreal", framing: "Close-up", subject: "Mira", action: "kneels by the lamp", gaze: "the lamp", setting: "A mine tunnel", light: "Lamp light" };

function cannedReplies() {
  const to = process.env.E2E_FAKE_REPLIES || path.resolve(__dirname, "../../../recordings/llweb-fake-replies.json");
  copyFileSync(path.resolve(__dirname, "fixtures", "llweb-replies.json"), to);
}

/** Generation code does not record a library prompt on keyframes yet (ll2's note), so the test stamps one. */
function stampPrompt(keyframeIds: string[], versionId: string) {
  return py(`
from sqlalchemy import text
from studio.db import owner_session
with owner_session() as s:
    n = s.execute(text("update keyframes set prompt_version_id = :v where id = any(:ids)"), {"v": "${versionId}", "ids": ${JSON.stringify(keyframeIds)}}).rowcount
    s.commit()
    print(n)
`);
}

async function liveId(req: APIRequestContext, key: string): Promise<string> {
  const d = await (await req.get(`/api/prompts/${key}`)).json();
  return d.live.id as string;
}

async function evalSet(req: APIRequestContext, name: string, cases: number) {
  const s = await req.post("/api/eval-sets", { headers: await csrf(req), data: { name, prompt_key: KEY } });
  expect(s.ok(), await s.text()).toBeTruthy();
  const id = (await s.json()).id as string;
  for (let i = 0; i < cases; i++) {
    const c = await req.post(`/api/eval-sets/${id}/cases`, {
      headers: await csrf(req),
      data: { variables: { ...VARS, action: `${VARS.action} ${i + 1}` }, human_verdict: i % 2 ? "approved" : "rejected" },
    });
    expect(c.ok(), await c.text()).toBeTruthy();
  }
  return id;
}

async function nav(page: Page) {
  return page.getByRole("navigation", { name: "Sections" });
}

test("5.3 + 6.6 + 3.4: three rejections for the lens cluster; suggest → candidate on the library page → eval on the mock provider → the flagged span in its trace", async ({
  page,
}) => {
  test.setTimeout(240_000);
  cannedReplies();
  await signUp(page, "Lena Lead", mail("owner"));
  const req = page.request;
  const shot = await projectWithDrafts(page, "Lamp tunnel", 3);
  expect(stampPrompt(shot.keyframes.map((k) => k.id), await liveId(req, KEY))).toBe("3");
  for (const k of shot.keyframes) await verdict(req, "keyframe", k.id, "rejected", "looks_at_lens");

  // the rail shows the learning screens to the lead
  const rail = await nav(page);
  for (const n of ["Models", "Evals & rubrics", "Feedback", "Traces"]) await expect(rail.getByRole("link", { name: n, exact: true })).toBeVisible();

  // 5.3 the feedback list groups the three rejections
  await rail.getByRole("link", { name: "Feedback" }).click();
  await expect(page.getByRole("heading", { name: "Feedback" })).toBeVisible();
  const row = page.getByTestId("clusters").getByRole("link", { name: /Looks at the lens/ });
  await expect(row).toContainText(KEY);
  await expect(row).toContainText("3");
  await row.click();

  await expect(page.getByTestId("cluster-week")).toHaveText("3 of 3 rejections this week");
  await expect(page.getByTestId("cluster-steps").locator('[data-stage="flagged"]')).toHaveClass(/now/);
  await expect(page.getByTestId("cluster-examples").locator("img")).toHaveCount(3);
  await expect(page.getByTestId("cluster-flags").locator("li")).toHaveCount(3);

  await page.getByRole("button", { name: "Suggest a fix" }).click();
  const sug = page.getByTestId("suggestion");
  await expect(sug).toContainText("gaze target", { timeout: 60_000 });
  // the cited craft entry links to its pack page; the made-up id was dropped
  await expect(sug.getByTestId("suggestion-entries").getByRole("link")).toHaveCount(1);
  await expect(sug.getByRole("link", { name: "Keyframe basics" })).toHaveAttribute("href", "/packs/composition-rubric/keyframe-basics");
  await expect(page.getByTestId("cluster-steps").locator('[data-stage="suggested"]')).toHaveClass(/now/);
  await expect(page.getByLabel("Proposed prompt text")).toHaveValue(/never at the camera or the lens/);
  await page.screenshot({ path: test.info().outputPath("feedback-cluster.png"), fullPage: true });

  await page.getByRole("button", { name: "Create candidate and test it" }).click();
  await expect(page).toHaveURL(new RegExp(`/prompts/${KEY.replace(".", "\\.")}\\?v=`));
  await expect(page.getByTestId("version-text")).toContainText("never at the camera or the lens");
  await expect(page.getByTestId("prompt-page").getByText("candidate", { exact: true })).toBeVisible();

  // 6.6 Run eval opens the quote dialog on /evals with the candidate chosen
  const setId = await evalSet(req, "Close-ups in the tunnel", 2);
  await page.getByRole("button", { name: "Run eval" }).click();
  await expect(page).toHaveURL(/\/evals\?prompt=/);
  const dlg = page.getByTestId("eval-dialog");
  await expect(dlg.getByLabel("Prompt")).toHaveValue(KEY);
  await expect(dlg.getByLabel("Candidate")).toContainText(/v1\.1 against live v1/);
  await expect(dlg.getByLabel("Eval set")).toHaveValue(setId);
  await expect(dlg.getByText("Fewer than 10 cases")).toBeVisible();
  await dlg.getByLabel("Project").selectOption(shot.projectId);
  await dlg.getByRole("button", { name: "Get a quote" }).click();
  await expect(dlg.getByTestId("eval-quote")).toContainText("cases × 2 versions");
  await dlg.getByRole("button", { name: "Run the eval" }).click();

  const run = page.getByTestId("eval-run").first();
  await expect(run).toHaveAttribute("data-status", "done", { timeout: 120_000 });
  await expect(run).toContainText(`${KEY} v1.1 vs v1`);
  await expect(run.getByTestId("run-won")).toBeVisible(); // the fake judge scores the candidate above live
  await expect(run.getByTestId("run-nums")).toContainText("/2");
  await expect(run.getByTestId("run-bars").locator(".b").first()).toBeVisible();
  await expect(run.getByText(/^(passed|blocked)$/)).toBeVisible();
  await expect(page.getByTestId("rubrics").locator('[data-rubric="keyframe-basics"]')).toContainText("Gaze");
  await page.screenshot({ path: test.info().outputPath("evals.png"), fullPage: true });

  // 3.4 from a rejected keyframe's flag to its flagged span
  await page.goto(`/feedback`);
  await page.getByTestId("clusters").getByRole("link", { name: /Looks at the lens/ }).click();
  await expect(page.getByTestId("cluster-steps").locator('[data-stage="evaluated"]')).toHaveClass(/now/);
  await page.getByTestId("cluster-flags").getByRole("link", { name: "trace" }).first().click();
  await expect(page).toHaveURL(/\/traces\/[0-9a-f-]+$/);
  const wf = page.getByTestId("waterfall");
  const flagged = wf.locator('[data-flag="true"]');
  await expect(flagged.first()).toBeVisible();
  await expect(flagged.first()).toHaveAttribute("data-kind", "generation");
  await expect(wf.locator('[data-kind="human"]').first()).toBeVisible();
  await flagged.first().click();
  await expect(page.getByTestId("span-panel")).toContainText("Flagged");
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.getByRole("button", { name: "Copy as JSON" }).click();
  await expect(page.getByText("Span copied as JSON.")).toBeVisible();
  const copied = JSON.parse(await page.evaluate(() => navigator.clipboard.readText()));
  expect(copied.flag).toBe(true);
  await page.screenshot({ path: test.info().outputPath("trace-flagged.png"), fullPage: true });

  // the list has the trace, and the failed filter narrows it
  await page.getByRole("link", { name: "Traces", exact: true }).first().click();
  await expect(page.getByTestId("trace-list")).toContainText("Lamp tunnel");
  await page.getByRole("button", { name: "failed" }).click();
  await expect(page).toHaveURL(/status=failed/);
  await expect(page.getByTestId("trace-totals")).toBeVisible();

  // 8.1 the rest of the loop: the winning candidate goes live, the cluster follows, a new keyframe made with it
  // carries it in its lineage, and approving that keyframe moves the shot's model pick
  const pick = await (await req.get(`/api/model-picks/for-shot/${shot.shotId}?kind=image`)).json();
  const approved = () => page.locator('[data-testid="model-ranking"] tr[data-model="mock:image"] td').nth(4);
  await page.goto(pick.ranking_url);
  await expect(approved()).toHaveText("0%"); // three rejections, no approval

  const cand = ((await (await req.get(`/api/prompts/${KEY}`)).json()).versions as { id: string; status: string; label: string }[]).find(
    (x) => x.status === "candidate",
  )!;
  await page.goto(`/prompts/${KEY}?v=${cand.id}`);
  await page.getByRole("button", { name: `Make v${cand.label} live` }).click();
  // evals-and-arena 4.4: the run's judge is not calibrated yet, so the promoter accepts that first
  await expect(page.getByTestId("uncalibrated-ack")).toContainText("is not calibrated");
  await page.getByRole("button", { name: `Accept the uncalibrated judge and make v${cand.label} live` }).click();
  await expect(page.getByText(`v${cand.label} is live.`)).toBeVisible();
  expect(await liveId(req, KEY)).toBe(cand.id);

  await page.goto(`/feedback`);
  await page.getByTestId("clusters").getByRole("link", { name: /Looks at the lens/ }).click();
  // live is the last step: reached, every step reads done and none is "now"
  await expect(page.getByTestId("cluster-steps").locator('[data-stage="live"]')).toHaveClass(/done/);
  await expect(page.getByTestId("cluster-steps").locator(".now")).toHaveCount(0);

  await startDrafts(req, shot.shotId, 1);
  const fresh = (await readyKeyframes(req, shot.shotId, 4)).at(-1)!;
  expect(stampPrompt([fresh.id], cand.id)).toBe("1");
  await page.goto(`/p/${shot.projectId}/shots/${shot.shotId}`);
  await page.getByTestId("keyframe-strip").getByRole("listitem", { name: new RegExp(`^Draft ${fresh.n},`) }).click();
  await expect(page.getByTestId("lineage-prompt")).toContainText(`${KEY} v${cand.label}`);
  await page.screenshot({ path: test.info().outputPath("lineage-new-version.png"), fullPage: true });

  await verdict(req, "keyframe", fresh.id, "approved");
  await page.goto(pick.ranking_url);
  await expect(approved()).toHaveText("25%"); // 1 of 4
  await page.screenshot({ path: test.info().outputPath("model-pick-after.png"), fullPage: true });
});

test("3.4 + 7.2 on the take page: a rejected take opens its trace at the flagged span; the shot's model pick and /models switch scenarios; save as test case", async ({
  page,
}) => {
  test.setTimeout(240_000);
  await signUp(page, "Tomas Takes", mail("takes"));
  const p = await projectWithTakes(page, "Rain platform");
  const req = page.request;
  const take = p.takes[0];
  await verdict(req, "take", take.id, "rejected", "face_morph");

  await page.goto(`/p/${p.projectId}/shots/${p.shotId}/takes`);
  const learn = page.getByTestId("take-learning");
  await expect(learn.getByTestId("open-trace")).toBeVisible({ timeout: 30_000 });
  // model pick for this shot
  const pick = learn.getByTestId("shot-model-pick");
  await expect(pick).toContainText("Model pick for this shot");
  await expect(pick.getByRole("link", { name: "see the ranking" })).toHaveAttribute("href", /\/models\?scenario=/);

  // save the take in view as a test case (a new company set)
  await learn.getByRole("button", { name: "Save as test case" }).click();
  await learn.getByLabel("New set name").fill("Takes to keep");
  await learn.getByRole("button", { name: "Save case" }).click();
  await expect(page.getByText("Saved as a test case")).toBeVisible();
  const sets = await (await req.get("/api/eval-sets")).json();
  expect(sets.find((s: { name: string }) => s.name === "Takes to keep")?.cases).toBe(1);

  // the take shown first is the one with the lineage in view; open the rejected one's trace
  const tl = await (await req.get(`/api/takes/${take.id}`)).json();
  expect(tl.trace_id).toBeTruthy();
  await page.goto(`/traces/${tl.trace_id}`);
  await expect(page.getByTestId("waterfall").locator('[data-flag="true"][data-kind="generation"]')).toBeVisible();
  await expect(page.getByTestId("span-panel")).toContainText("Flagged");
  await expect(page.getByTestId("trace-meta")).toContainText("Rain platform");

  // the take page link goes to a trace too
  await page.goBack();
  await page.goto(`/p/${p.projectId}/shots/${p.shotId}/takes`);
  await page.getByTestId("open-trace").click();
  await expect(page).toHaveURL(/\/traces\/[0-9a-f-]+$/);
  await expect(page.getByTestId("waterfall")).toBeVisible();

  // 7.2 /models: formula, scenario chips, the suggested row follows the scenario
  await page.goto("/models");
  await expect(page.getByRole("heading", { name: "Model picks" })).toBeVisible();
  await expect(page.getByTestId("model-formula")).toContainText("max(0.3, 1 − votes / 150)");
  const chips = page.getByRole("group", { name: "Scenario" }).getByRole("button");
  expect(await chips.count()).toBeGreaterThan(1);
  // General holds this workspace's one approved keyframe, so the mock model has a team rating and is suggested
  await expect(chips.filter({ hasText: "General" })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("model-suggested")).toContainText("Mock image");
  await expect(page.getByTestId("model-suggested")).toContainText("1 vote");
  // a scenario with no benchmark and no verdicts suggests nothing, and says so
  await chips.filter({ hasText: "Hands and props insert" }).click();
  await expect(page).toHaveURL(/scenario=[a-z-]+&kind=image/);
  await expect(page.getByTestId("model-card")).toHaveAttribute("data-for", /^(?!general\|)[a-z-]+\|image$/);
  await expect(page.getByTestId("no-suggestion")).toBeVisible();
  await expect(page.getByTestId("model-suggested")).toHaveCount(0);
  await expect(page.getByTestId("model-ranking")).toContainText("Skipped:");
  // switching back brings the suggested row back
  await chips.filter({ hasText: "General" }).click();
  await expect(page.getByTestId("model-card")).toHaveAttribute("data-for", "general|image");
  await expect(page.getByTestId("model-suggested")).toContainText("Mock image");
  await page.getByRole("group", { name: "Output" }).getByRole("button", { name: "Takes (video)" }).click();
  await expect(page).toHaveURL(/kind=video/);
  await expect(page.getByTestId("model-card")).toHaveAttribute("data-for", "general|video");
  await expect(page.getByTestId("model-ranking")).toContainText(/Mock video/i);
  await expect(page.getByTestId("model-ranking")).not.toContainText("Mock image");
  await page.screenshot({ path: test.info().outputPath("models.png"), fullPage: true });
});

test("guests and viewers: a client sees none of the learning screens, a reviewer reads without acting, a guest must sign in", async ({
  page,
  browser,
  baseURL,
}) => {
  test.setTimeout(180_000);
  await signUp(page, "Olga Owner", mail("viewers-owner"));
  const shot = await projectWithDrafts(page, "Viewer check", 1);
  await verdict(page.request, "keyframe", shot.keyframes[0].id, "rejected", "wrong_outfit");
  const clusters = await (await page.request.get("/api/feedback/clusters")).json();
  const clusterId = clusters[0].id as string;
  const traces = await (await page.request.get("/api/traces")).json();
  const traceId = traces.traces[0].id as string;

  // client: no links in the rail; every page says it is for the team; the API refuses
  const client = await join(page, browser, baseURL, "client", "Cleo Client", mail("viewers-client"));
  await client.page.goto("/");
  const crail = client.page.getByRole("navigation", { name: "Sections" });
  await expect(crail).toBeVisible();
  for (const n of ["Models", "Evals & rubrics", "Feedback", "Traces"]) await expect(crail.getByRole("link", { name: n, exact: true })).toHaveCount(0);
  await client.page.goto("/settings");
  await expect(client.page.getByRole("region", { name: "Generation" })).toBeVisible();
  await expect(client.page.getByRole("link", { name: "Model picks", exact: true })).toHaveCount(0);
  for (const [url, msg] of [
    ["/traces", "Traces are for the production team."],
    [`/traces/${traceId}`, "Traces are for the production team."],
    ["/feedback", "Feedback is for the production team."],
    [`/feedback/${clusterId}`, "Feedback is for the production team."],
    ["/evals", "Evals are for the production team."],
    ["/models", "Model picks are for the production team."],
  ]) {
    await client.page.goto(url);
    await expect(client.page.getByText(msg)).toBeVisible();
  }
  for (const api of ["/api/traces", `/api/traces/${traceId}`, "/api/feedback/clusters", "/api/evals/runs", "/api/rubrics", "/api/model-picks"])
    expect((await client.page.request.get(api)).status(), api).toBe(403);
  await client.ctx.close();

  // reviewer: reads feedback, traces, evals and models, but has no Suggest, New eval or candidate controls
  const rev = await join(page, browser, baseURL, "reviewer", "Remy Reviewer", mail("viewers-rev"));
  await rev.page.goto(`/feedback/${clusterId}`);
  await expect(rev.page.getByTestId("cluster-flags").locator("li")).toHaveCount(1);
  await expect(rev.page.getByRole("button", { name: /Suggest a fix|new suggestion/ })).toHaveCount(0);
  await expect(rev.page.getByTestId("proposed")).toHaveCount(0);
  await rev.page.goto("/evals");
  await expect(rev.page.getByRole("heading", { name: "Runs" })).toBeVisible();
  await expect(rev.page.getByRole("button", { name: "New eval" })).toHaveCount(0);
  await rev.page.goto(`/traces/${traceId}`);
  await expect(rev.page.getByTestId("waterfall")).toBeVisible();
  await rev.page.goto("/models");
  await expect(rev.page.getByTestId("model-formula")).toBeVisible();
  await rev.ctx.close();

  // producer: may start an eval and read the eval sets (evals.run, ll2 6d19535); writing sets stays evals.manage
  const prod = await join(page, browser, baseURL, "producer", "Pia Producer", mail("viewers-prod"));
  expect((await prod.page.request.get("/api/eval-sets")).status()).toBe(200);
  await prod.page.goto("/evals");
  await prod.page.getByRole("button", { name: "New eval" }).click();
  await expect(prod.page.getByTestId("eval-dialog")).toBeVisible();
  await expect(prod.page.getByTestId("eval-sets-denied")).toHaveCount(0);
  await prod.ctx.close();

  // a guest with no session is sent to sign in; the API answers 401
  const gctx = await browser.newContext({ baseURL });
  const guest = await gctx.newPage();
  for (const url of ["/traces", `/traces/${traceId}`, "/feedback", "/evals", "/models"]) {
    await guest.goto(url);
    await expect(guest).toHaveURL(/\/signin\?next=/);
  }
  for (const api of ["/api/traces", "/api/feedback/clusters", "/api/evals/runs", "/api/model-picks"])
    expect((await guest.request.get(api)).status(), api).toBe(401);
  await gctx.close();
});
