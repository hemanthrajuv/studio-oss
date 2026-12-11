// SPDX-License-Identifier: AGPL-3.0-or-later
import { expect, test } from "@playwright/test";
import { csrf, newProject, signUp } from "./gen-helpers";
import { cannedReplies, evalSet, KEY } from "./evals-helpers";
import { join } from "./review-helpers";

// evals-and-arena web (st-llweb): 3.4 Runs and Online tabs.
// Needs the API behind /api and a worker (pools llm, gen, render) with the fake model adapter reading
//   STUDIO_FAKE_REPLIES=<repo>/recordings/llweb-fake-replies.json   (tests copy fixtures/llweb-replies.json there)
// Only the mock provider makes pictures; no paid provider and no language model is called.

const stamp = `${Date.now()}-${Math.floor(Math.random() * 1e6)}`;
const mail = (who: string) => `ea-web-${who}-${stamp}@studio.test`;

test("3.4 the owner creates a monitor on the mock provider: quote, approve, the first run is listed; a variant run shows side by side on Runs", async ({
  page,
}) => {
  test.setTimeout(240_000);
  cannedReplies();
  await signUp(page, "Mona Monitor", mail("owner"));
  const projectId = await newProject(page, "Tunnel checks");
  const req = page.request;
  const setId = await evalSet(req, "Tunnel close-ups", 2);

  // Online tab: create the monitor through the quote
  await page.goto("/evals");
  await page.getByRole("tab", { name: "Online" }).click();
  await expect(page.getByTestId("no-monitors")).toBeVisible();
  await page.getByRole("button", { name: "New monitor" }).click();
  const dlg = page.getByTestId("monitor-dialog");
  await dlg.getByLabel("Prompt").selectOption(KEY);
  await expect(dlg.getByLabel("Eval set")).toHaveValue(setId);
  await dlg.getByLabel("Model").selectOption("mock:image");
  await dlg.getByLabel("Project").selectOption(projectId);
  await dlg.getByLabel("daily").check();
  await dlg.getByLabel("Monthly budget").fill("5");
  await dlg.getByRole("button", { name: "Get a quote" }).click();
  const q = dlg.getByTestId("monitor-quote");
  await expect(q).toContainText("cases a run");
  await expect(q).toContainText("runs a month (daily)");
  await expect(dlg.getByTestId("monitor-quote-run")).toBeVisible();
  await page.screenshot({ path: test.info().outputPath("monitor-quote.png"), fullPage: true });
  await dlg.getByRole("button", { name: /^Approve up to \$5\.00 a month and create$/ }).click();
  await expect(page.getByText("Monitor created. Its first run starts now.")).toBeVisible();

  const mon = page.getByTestId("monitor").first();
  await expect(mon).toContainText(KEY);
  await expect(mon).toContainText("daily");
  await expect(mon.getByTestId("monitor-budget")).toContainText("of $5.00 this month");
  // the first run is queued at once and listed when it finishes; it becomes the baseline
  await expect(mon.getByTestId("monitor-runs").locator('li[data-status="done"]')).toHaveCount(1, { timeout: 120_000 });
  await expect(mon.getByTestId("monitor-runs")).toContainText("baseline");
  await page.screenshot({ path: test.info().outputPath("monitor.png"), fullPage: true });

  // pause and resume
  await mon.getByRole("button", { name: "Pause" }).click();
  await expect(mon).toHaveAttribute("data-status", "paused");
  await mon.getByRole("button", { name: "Resume" }).click();
  await expect(mon).toHaveAttribute("data-status", "active");

  // the monitor's run shows on Runs too, as a monitor run
  await page.getByRole("tab", { name: "Runs" }).click();
  await expect(page.getByTestId("variant-run").filter({ hasText: "monitor run" })).toHaveCount(1);

  // a variant run (started through the API: two variants of the live version) shows each variant side by side
  const vq = await req.post("/api/evals/quote", {
    headers: await csrf(req),
    data: { prompt_key: KEY, eval_set: setId, project_id: projectId, variants: [{ key: "A", model: "mock:image" }, { key: "B", model: "mock:image" }] },
  });
  expect(vq.ok(), await vq.text()).toBeTruthy();
  const st = await req.post("/api/evals/runs", { headers: await csrf(req), data: { quote_id: (await vq.json()).quote_id } });
  expect(st.ok(), await st.text()).toBeTruthy();
  await page.reload();
  const vr = page.getByTestId("variant-run").filter({ hasText: "2 variants" });
  await expect(vr).toHaveAttribute("data-status", "done", { timeout: 120_000 });
  await expect(vr.getByTestId("variant-bars").locator("[data-variant]")).toHaveCount(2);
  await expect(vr.locator('[data-variant="A"]')).toContainText("/2 passed");
  await expect(vr.locator('[data-variant="B"]')).toContainText("B: v1 on mock:image");
  await page.screenshot({ path: test.info().outputPath("variant-run.png"), fullPage: true });
});

test("3.4 viewers: a reviewer and a producer see monitors without the controls; a client sees no evals", async ({ page, browser, baseURL }) => {
  test.setTimeout(180_000);
  await signUp(page, "Omar Owner", mail("viewers-owner"));
  await newProject(page, "Viewer checks");

  for (const [role, name] of [
    ["reviewer", "Remy Reviewer"],
    ["producer", "Pia Producer"],
  ] as const) {
    const who = await join(page, browser, baseURL, role, name, mail(`viewers-${role}`));
    await who.page.goto("/evals");
    await who.page.getByRole("tab", { name: "Online" }).click();
    await expect(who.page.getByTestId("online")).toBeVisible();
    await expect(who.page.getByRole("button", { name: "New monitor" })).toHaveCount(0);
    expect((await who.page.request.get("/api/evals/monitors")).status()).toBe(200);
    await who.ctx.close();
  }

  const client = await join(page, browser, baseURL, "client", "Cleo Client", mail("viewers-client"));
  await client.page.goto("/evals");
  await expect(client.page.getByText("Evals are for the production team.")).toBeVisible();
  expect((await client.page.request.get("/api/evals/monitors")).status()).toBe(403);
  await client.ctx.close();

  const gctx = await browser.newContext({ baseURL });
  const guest = await gctx.newPage();
  await guest.goto("/evals");
  await expect(guest).toHaveURL(/\/signin\?next=/);
  expect((await guest.request.get("/api/evals/monitors")).status()).toBe(401);
  await gctx.close();
});
