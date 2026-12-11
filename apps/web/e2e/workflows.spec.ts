// SPDX-License-Identifier: AGPL-3.0-or-later
import { writeFileSync, readFileSync } from "node:fs";
import path from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { csrf, makeShot, newProject, openGateD, setModel, signUp } from "./gen-helpers";
import { addToProject, join } from "./review-helpers";

// workflows web: 3.3 the /workflows list and /workflows/[id] editor; 4.7 the "Run a workflow" dialog on the
// board and the run page. API by st-wf1. Needs the API and a worker (pool llm) with the fake model reading the
// file named by E2E_FAKE_REPLIES. The fake judge (feature workflow.judge) scores 0.52 unless the judged text
// carries MARK; the premise revision (its prompt carries the judge's "Judge:" notes) and the script draft carry
// it, so a draft run's premise is sent back once and then passes.

const REPLIES = process.env.E2E_FAKE_REPLIES || path.resolve(__dirname, "../../../recordings/lsweb-fake-replies.json");
const WRITING = JSON.parse(readFileSync(path.resolve(__dirname, "fixtures/writing-replies.json"), "utf8"));
const MARK = "Twelve hooks, one tag left.";
const stamp = Date.now();
const mail = (who: string) => `${who}-wf-${stamp}@example.com`;

const step = (key: string, kind: string, extra: Record<string, unknown> = {}) => ({ key, kind, after: [], inputs: {}, gate: { type: "none" }, ...extra });
const STORY_DRAFT = {
  schema: "studio.workflow/1",
  defaults: { max_rounds: 3 },
  steps: [
    step("premise", "dev.premise.draft", { inputs: { idea: "project.idea" }, gate: { type: "judge", rubric_id: "story-rubric", pass_score: 0.7 } }),
    step("script", "dev.script.draft", { after: ["premise"], inputs: { premise: "steps.premise.output" }, gate: { type: "judge", rubric_id: "story-rubric", pass_score: 0.7 } }),
    step("critique", "dev.script.critique", { after: ["script"], inputs: { script: "steps.script.output" } }),
    step("keyframes", "gen.keyframes.draft", { after: ["critique"], inputs: { shots: "project.shots" } }),
  ],
};
const GATE_B = {
  schema: "studio.workflow/1",
  defaults: { max_rounds: 2 },
  steps: [
    step("premise", "dev.premise.draft", { inputs: { idea: "project.idea" } }),
    step("script", "dev.script.draft", { after: ["premise"], inputs: { premise: "steps.premise.output" }, gate: { type: "human", stage_gate: "Gate B" } }),
    step("critique", "dev.script.critique", { after: ["script"], inputs: { script: "steps.script.output" } }),
  ],
};

async function fakes(req: APIRequestContext) {
  const rubric = await (await req.get("/api/rubrics/story-rubric")).json();
  const live = rubric.versions.find((v: { status: string }) => v.status === "live");
  const judged = (score: number) => ({
    criteria: live.criteria.map((c: { key: string }) => ({ key: c.key, score, note: score < 0.7 ? "The want is told, not shown." : "Holds.", failed_tiles: [] })),
    notes: score < 0.7 ? "Sharpen the hook." : "",
  });
  writeFileSync(
    REPLIES,
    JSON.stringify({
      ...WRITING,
      "writing.premise": { ...WRITING["writing.premise"], when: [{ prompt_contains: "Judge:", text: `${MARK}\n\n${WRITING["writing.premise"].text}` }] },
      "writing.script_draft": { text: `${MARK}\n\n${WRITING["writing.script_draft"].text}` }, // first: a trailing facts block is split off
      "workflow.judge": { data: judged(0.52), cost_usd: 0.01, when: [{ prompt_contains: MARK, data: judged(0.81), cost_usd: 0.01 }] },
      "workflow.draft_template": { data: { ...GATE_B, steps: GATE_B.steps.filter((s) => s.key !== "critique") } },
    }),
  );
}

async function projectWithIdea(page: Page, title: string) {
  const projectId = await newProject(page, title);
  const r = await page.request.post(`/api/projects/${projectId}/writing/start`, { headers: await csrf(page.request), data: { entry: "idea", text: "A woman who counts everything waits for a flooded mine to give back her son.", brief: "" } });
  expect(r.ok(), await r.text()).toBeTruthy();
  // Gate A passed on an approved premise: the script steps need it (the run does not pass stage gates itself)
  const h = await csrf(page.request);
  const premise = await (await page.request.post(`/api/projects/${projectId}/items/premise/versions`, { headers: h, data: { body: "A wife counts the tags." } })).json();
  const stages = (await (await page.request.get(`/api/projects/${projectId}/stages`)).json()) as { id: string; kind: string; checklist: unknown[] }[];
  const st = stages.find((s) => s.kind === "premise")!;
  for (let i = 0; i < st.checklist.length; i++) await page.request.put(`/api/projects/${projectId}/stages/${st.id}/checks/${i}`, { headers: h, data: { checked: true } });
  const ok = await (await page.request.post(`/api/projects/${projectId}/versions/${premise.id}/approve?pass_gate=true`, { headers: h, data: {} })).json();
  expect(ok.gate?.passed, JSON.stringify(ok)).toBe(true);
  return projectId;
}

async function template(page: Page, name: string, definition: object) {
  const r = await page.request.post("/api/workflow-templates", { headers: await csrf(page.request), data: { name, definition, note: "made in the test" } });
  expect(r.status(), await r.text()).toBe(201);
  return (await r.json()).id as string;
}

test.afterAll(() => writeFileSync(REPLIES, "{}"));

test("3.3 clone the Film pipeline, change the script step's model, save as version 2; built-in unchanged; conflicts, copilot draft and roles", async ({ page, browser, baseURL }) => {
  test.setTimeout(180_000);
  await signUp(page, "Wes Owner", mail("owner"));
  await fakes(page.request);

  await page.getByRole("link", { name: "Workflows" }).click();
  const list = page.getByTestId("templates");
  await expect(list.locator("tr[data-template='Film pipeline']")).toContainText("built in");

  // the built-in is read-only and offers a clone
  await list.getByRole("link", { name: "Film pipeline" }).click();
  const ed = page.getByTestId("workflow-editor");
  await expect(ed.getByTestId("builtin-note")).toContainText("cannot be changed");
  await expect(ed.getByLabel("Model for Script")).toBeDisabled();
  await expect(ed.locator("tr[data-step='keyframes']")).toContainText("paid");
  await ed.getByRole("button", { name: "Clone it to make your own" }).click();
  await expect(page.getByRole("heading", { name: "Film pipeline (copy)", exact: true })).toBeVisible();
  await expect(ed.getByTestId("open-version")).toHaveText("version 1 of 1");
  const copyId = decodeURIComponent(new URL(page.url()).pathname.split("/").pop()!);

  // change the script step's model and save as version 2 with a note
  await ed.getByLabel("Model for Script").selectOption("claude-opus-5-5");
  await ed.getByLabel("What changed").fill("Script on Opus");
  await ed.getByRole("button", { name: "Save as version 2" }).click();
  await expect(ed.getByTestId("open-version")).toHaveText("version 2 of 2");
  await ed.getByRole("button", { name: "Versions (2)" }).click();
  const drawer = page.getByTestId("versions");
  await expect(drawer.locator("[data-version='2']")).toContainText("Script on Opus");
  await expect(drawer.getByTestId("version-diff").locator("[data-changed='script']")).toContainText("model — → claude-opus-5-5");
  await page.screenshot({ path: "../../recordings/lsweb-playwright/workflow-editor.png", fullPage: true });
  await drawer.getByRole("button", { name: "Close versions" }).click();

  // the built-in is unchanged
  const builtin = await (await page.request.get("/api/workflow-templates/builtin:film-pipeline")).json();
  expect(builtin.latest_version).toBe(1);
  expect(builtin.versions[0].definition.steps.find((s: { key: string }) => s.key === "script").model).toBeNull();
  await page.goto("/workflows");
  await expect(page.getByTestId("templates").locator("tr[data-template='Film pipeline (copy)'] td.num")).toHaveText("2");
  await expect(page.getByTestId("templates").locator("tr[data-template='Film pipeline'] td.num")).toHaveText("1");

  // someone else saves version 3 meanwhile: this editor's save is refused and offers the latest
  await page.goto(`/workflows/${encodeURIComponent(copyId)}`);
  await expect(ed.getByTestId("open-version")).toHaveText("version 2 of 2");
  const v2 = (await (await page.request.get(`/api/workflow-templates/${copyId}`)).json()).versions[1].definition;
  const other = await page.request.post(`/api/workflow-templates/${copyId}/versions`, { headers: await csrf(page.request), data: { base_version: 2, definition: v2, note: "elsewhere" } });
  expect(other.status(), await other.text()).toBe(201);
  await ed.getByLabel("Gate for Critique").selectOption("judge");
  await ed.getByRole("button", { name: "Save as version 3" }).click();
  await expect(ed.getByTestId("conflict")).toContainText("Someone saved version 3");
  await ed.getByRole("button", { name: "Open version 3" }).click();
  await expect(ed.getByTestId("open-version")).toHaveText("version 3 of 3");

  // build with the copilot: the proposal's diff is shown and taken into the editor, nothing saved until Save
  await ed.getByRole("button", { name: "Build with the copilot" }).click();
  const panel = page.getByTestId("copilot-panel");
  await panel.getByLabel("Describe the workflow you want").fill("just the premise and the script, script waits at Gate B");
  await panel.getByRole("button", { name: "Draft it" }).click();
  const proposal = panel.getByTestId("proposal-diff");
  await expect(proposal).toContainText("Removed:", { timeout: 60_000 });
  await expect(proposal).toContainText("keyframes");
  await panel.getByRole("button", { name: "Accept into the editor" }).click();
  await expect(ed.locator("tr[data-step]")).toHaveCount(2);
  expect((await (await page.request.get(`/api/workflow-templates/${copyId}`)).json()).latest_version).toBe(3);
  await expect(ed.getByRole("button", { name: "Save as version 4" })).toBeEnabled();

  // a director runs workflows but does not edit them; a client sees no workflows; the API refuses their save
  const dir = await join(page, browser, baseURL, "director", "Dee Director", mail("director"));
  await dir.page.goto("/workflows");
  await expect(dir.page.getByRole("link", { name: "Workflows" })).toBeVisible();
  await expect(dir.page.getByRole("button", { name: "Clone Film pipeline" })).toHaveCount(0);
  await dir.page.goto(`/workflows/${encodeURIComponent(copyId)}`);
  await expect(dir.page.getByLabel("Model for Script")).toBeDisabled();
  const refused = await dir.page.request.post(`/api/workflow-templates/${copyId}/versions`, { headers: await csrf(dir.page.request), data: { base_version: 3, definition: v2, note: "x" } });
  expect(refused.status()).toBe(403);
  await dir.ctx.close();
  const cli = await join(page, browser, baseURL, "client", "Cleo Client", mail("client"));
  await cli.page.goto("/workflows");
  await expect(cli.page.getByTestId("empty-state")).toContainText("Workflows are for the people who run the production");
  await expect(cli.page.getByRole("link", { name: "Workflows" })).toHaveCount(0);
  expect((await cli.page.request.get("/api/workflow-templates")).status()).toBe(403);
  await cli.ctx.close();

  // signed out: sent to sign in, and the API answers 401
  const anon = await browser.newContext({ baseURL });
  const ap = await anon.newPage();
  await ap.goto(`/workflows/${encodeURIComponent(copyId)}`);
  await expect(ap).toHaveURL(/\/signin/);
  expect((await ap.request.get("/api/workflow-templates")).status()).toBe(401);
  await anon.close();
});

test("4.7 a draft run from the board: the premise is sent back with reasons, passes on round 2, and the run finishes", async ({ page }) => {
  test.setTimeout(240_000);
  await signUp(page, "Rae Runner", mail("runner"));
  await fakes(page.request);
  const projectId = await projectWithIdea(page, `Draft run ${stamp}`);
  await template(page, "Story draft", STORY_DRAFT);
  // the paid step: draft keyframes for one shot (two drafts) on the mock image provider at $0.25 a picture (Gate D open)
  await openGateD(page.request, projectId);
  await makeShot(page.request, projectId, "1A");
  await setModel(page.request, projectId, "keyframe_draft", "mock:image", { mock_price_usd: 0.25 });

  await page.goto(`/p/${projectId}/board`);
  await page.getByTestId("board-workflows").getByRole("button", { name: "Run a workflow" }).click();
  const dlg = page.getByTestId("run-dialog");
  await dlg.getByLabel("Workflow").selectOption({ label: "Story draft" });
  await dlg.getByLabel("Draft").check();
  const quote = dlg.getByTestId("run-quote");
  await expect(quote.locator("tr[data-step]")).toHaveCount(1); // only the paid step is quoted
  await expect(quote.locator("tr[data-step='keyframes']")).toContainText("$0.50"); // two drafts for the shot at $0.25
  await expect(dlg.getByTestId("quote-total")).toContainText("$0.50");
  await expect(dlg.getByRole("button", { name: "Start the run" })).toBeDisabled(); // no yes to the spend yet
  await dlg.getByLabel("Budget for this run (USD)").fill("1");
  await dlg.getByLabel("Yes, spend up to $1.00 on this run").check();
  await dlg.getByRole("button", { name: "Start the run" }).click();

  const run = page.getByTestId("run-page");
  await expect(run.getByRole("heading", { name: "Story draft v1", exact: true })).toBeVisible();
  await expect(run).toHaveAttribute("data-state", "succeeded", { timeout: 180_000 });
  await expect(run.getByTestId("run-state")).toHaveText("finished");

  const premise = run.locator("[data-step='premise']");
  await expect(premise.locator("[data-round]")).toHaveCount(2);
  const r1 = premise.locator("[data-round='1']");
  await expect(r1).toHaveAttribute("data-state", "failed");
  await expect(r1).toContainText("sent back");
  await expect(r1.getByTestId("score")).toContainText("0.52");
  await expect(r1.getByTestId("judge-reasons")).toContainText("The want is told, not shown.");
  await expect(r1.getByTestId("judge-reasons")).toContainText("Sharpen the hook.");
  const r2 = premise.locator("[data-round='2']");
  await expect(r2).toHaveAttribute("data-state", "passed");
  await expect(r2.getByTestId("score")).toContainText("0.81");
  await expect(r2.getByTestId("revision-notes")).toContainText("Sharpen the hook.");
  await expect(r2.getByRole("link", { name: /^Output/ })).toHaveAttribute("href", `/p/${projectId}/premise`);
  await expect(run.locator("[data-step='script'] [data-round]")).toHaveCount(1);
  await expect(run.locator("[data-step='critique']")).toHaveAttribute("data-state", "passed");
  // three judged rounds at $0.01 and two $0.25 drafts, against the $1.00 budget
  await expect(run.getByTestId("run-cost")).toContainText("Spent $0.53 of $1.00");
  await expect(run.getByTestId("run-cost").getByLabel("Spent 53% of the budget")).toBeVisible();
  await expect(run.locator("[data-step='keyframes'] [data-round='1']")).toContainText("$0.50");
  await expect(run.locator("[data-step='keyframes'] [data-round='1']").getByRole("link", { name: /^Output/ })).toHaveAttribute("href", `/p/${projectId}/shots`);
  await expect(r2.getByRole("link", { name: "Trace" })).toBeVisible();
  await page.screenshot({ path: "../../recordings/lsweb-playwright/workflow-run-draft.png", fullPage: true });

  // the board lists the run
  await page.goto(`/p/${projectId}/board`);
  await expect(page.getByTestId("board-workflows").getByRole("link", { name: /Story draft v1/ })).toContainText("finished");
});

test("4.7 a reviewed run waits at Gate B until the script is approved, then goes on", async ({ page, browser, baseURL }) => {
  test.setTimeout(240_000);
  await signUp(page, "Rio Reviewer", mail("reviewed"));
  await fakes(page.request);
  const projectId = await projectWithIdea(page, `Reviewed run ${stamp}`);
  await template(page, "Premise then script", GATE_B);

  await page.goto(`/p/${projectId}/board`);
  await page.getByTestId("board-workflows").getByRole("button", { name: "Run a workflow" }).click();
  const dlg = page.getByTestId("run-dialog");
  await dlg.getByLabel("Workflow").selectOption({ label: "Premise then script" });
  await expect(dlg.getByLabel("Reviewed")).toBeChecked();
  await dlg.getByRole("button", { name: "Start the run" }).click();

  const run = page.getByTestId("run-page");
  await expect(run).toHaveAttribute("data-state", "waiting_review", { timeout: 120_000 });
  await expect(run.getByTestId("pause-reason")).toContainText("Waiting for review");
  await expect(run.locator("[data-step='script'] [data-round='1']")).toHaveAttribute("data-state", "waiting_review");
  await expect(run.locator("[data-step='critique']")).toContainText("Not started.");
  await page.screenshot({ path: "../../recordings/lsweb-playwright/workflow-run-gate-b.png", fullPage: true });
  const runUrl = page.url();

  // a client of the project cannot see the run's controls or start runs (the API refuses them)
  const cli = await join(page, browser, baseURL, "client", "Cleo Client", mail("client2"));
  expect((await cli.page.request.get(runUrl.replace(/.*\/p\/[^/]+\/runs\//, "/api/workflow-runs/"))).status()).toBe(404); // not on the project
  await addToProject(page, projectId, cli.userId, "client");
  await cli.page.goto(runUrl);
  await expect(cli.page.getByTestId("run-page")).toHaveAttribute("data-state", "waiting_review");
  await expect(cli.page.getByTestId("run-page").getByRole("button")).toHaveCount(0); // no Pause, Accept or Cancel
  await cli.page.goto(`/p/${projectId}/board`);
  await expect(cli.page.getByRole("button", { name: "Run a workflow" })).toHaveCount(0);
  expect((await cli.page.request.post(`/api/projects/${projectId}/workflow-runs`, { headers: await csrf(cli.page.request), data: { template_id: "builtin:film-pipeline" } })).status()).toBe(403);
  expect((await cli.page.request.post(`/api/workflow-runs/${runUrl.split("/").pop()}/cancel`, { headers: await csrf(cli.page.request), data: {} })).status()).toBe(403);
  await cli.ctx.close();

  // approve the script the run made at Gate B; the run goes on to the critique and finishes
  const detail = await (await page.request.get(`/api/workflow-runs/${runUrl.split("/").pop()}`)).json();
  const scriptVersion = detail.steps.find((s: { key: string }) => s.key === "script").rounds[0].output.id;
  const ok = await page.request.post(`/api/projects/${projectId}/versions/${scriptVersion}/approve`, { headers: await csrf(page.request), data: {} });
  expect(ok.ok(), await ok.text()).toBeTruthy();
  await expect(run).toHaveAttribute("data-state", "succeeded", { timeout: 120_000 });
  await expect(run.locator("[data-step='script'] [data-round='1']")).toHaveAttribute("data-state", "passed");
  await expect(run.locator("[data-step='critique']")).toHaveAttribute("data-state", "passed");
});
