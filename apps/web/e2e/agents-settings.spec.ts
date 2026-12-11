// SPDX-License-Identifier: AGPL-3.0-or-later
import { expect, test } from "@playwright/test";
import { signUp } from "./gen-helpers";
import { join } from "./review-helpers";

// agent-security 6.5: Settings → Agents & security and the paused banner. Needs the API behind /api; no model
// is called (switches, limits, domains and the audit log are plain requests). Owners manage; producers read
// the audit log; directors see the banner but not the page; clients see neither; guests must sign in.

const stamp = `${Date.now()}-${Math.floor(Math.random() * 1e6)}`;
const mail = (who: string) => `lsweb-${who}-${stamp}@studio.test`;

test("6.5 the owner pauses the copilot group, sees the banner and the switch in the audit log, resumes; limits, domains and CSV; other roles see what they may", async ({
  page,
  browser,
  baseURL,
}) => {
  await signUp(page, "Ada Owner", mail("ag-owner"));
  const director = await join(page, browser, baseURL, "director", "Dora Director", mail("ag-director"));
  const producer = await join(page, browser, baseURL, "producer", "Pete Producer", mail("ag-producer"));

  await page.goto("/settings");
  await page.getByRole("link", { name: "Agents & security" }).click();
  await expect(page).toHaveURL(/\/settings\/agents$/);
  await expect(page.getByRole("heading", { name: "Agents & security" })).toBeVisible();
  await expect(page.getByTestId("agents-paused-banner")).toHaveCount(0);

  // pause the copilot group
  const copilot = page.locator("[data-switch='copilot']");
  await expect(copilot).toContainText("running");
  await copilot.getByRole("switch", { name: "Copilot running" }).click();
  await expect(page.getByText("Copilot paused.")).toBeVisible();
  await expect(copilot).toContainText("paused");
  await expect(page.getByTestId("agents-paused-banner")).toContainText("Paused: Copilot");

  // the switch is in the audit log, and the decision filter finds it
  const log = page.getByTestId("audit-log");
  const row = log.locator("[data-decision='paused']").first();
  await expect(row).toContainText("agents.switch");
  await expect(row).toContainText("copilot");
  await expect(row).toContainText("Ada Owner");
  await log.getByLabel("Decision").selectOption("paused");
  await expect(log.locator("tbody tr")).toHaveCount(1);
  await page.screenshot({ path: test.info().outputPath("agents-paused.png"), fullPage: true });
  const csv = log.getByRole("link", { name: "Export CSV" });
  await expect(csv).toHaveAttribute("href", "/api/agents/calls.csv?decision=paused");
  const body = await (await page.request.get((await csv.getAttribute("href"))!)).text();
  expect(body.split("\n")[0]).toContain("decision");
  expect(body).toContain("agents.switch");
  await log.getByLabel("Decision").selectOption("");

  // the banner follows the person to other pages; a director sees it too but not the settings page
  await page.goto("/");
  await expect(page.getByTestId("agents-paused-banner")).toContainText("Paused: Copilot");
  await director.page.goto("/");
  await expect(director.page.getByTestId("agents-paused-banner")).toContainText("Paused: Copilot");
  await expect(director.page.getByTestId("agents-paused-banner").getByRole("link")).toHaveCount(0);
  await director.page.goto("/settings/agents");
  await expect(director.page.getByTestId("empty-state").getByText("Only the workspace owner and producers see the agents")).toBeVisible();
  await expect(director.page.getByTestId("audit-log")).toHaveCount(0);

  // a producer reads the switches and the audit log but cannot flip a switch or edit limits and domains
  await producer.page.goto("/settings/agents");
  await expect(producer.page.locator("[data-switch='copilot']")).toContainText("paused");
  await expect(producer.page.getByRole("switch")).toHaveCount(0);
  await expect(producer.page.getByTestId("audit-log").locator("[data-decision='paused']").first()).toContainText("agents.switch");
  await expect(producer.page.getByRole("button", { name: "Save limit" })).toHaveCount(0);
  await expect(producer.page.getByTestId("research-domains")).toHaveCount(0);

  // resume: the banner goes and the log records the resume
  await page.goto("/settings/agents");
  await page.locator("[data-switch='copilot']").getByRole("switch", { name: "Copilot running" }).click();
  await expect(page.getByText("Copilot resumed.")).toBeVisible();
  await expect(page.getByTestId("agents-paused-banner")).toHaveCount(0);
  await expect(log.locator("[data-decision='confirmed']").first()).toContainText("resumed by Ada Owner");

  // Pause all asks first and says what stops; cancel leaves everything running
  await page.locator("[data-switch='*']").getByRole("switch", { name: "All agents running" }).click();
  const dialog = page.getByRole("dialog", { name: "Pause all agents?" });
  await expect(dialog).toContainText("keep working");
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(page.locator("[data-switch='*']")).toContainText("running");

  // a limit for one job agent, then back to the default
  const limits = page.getByTestId("agent-limits");
  await limits.getByLabel("Agent").selectOption("critique");
  await limits.getByLabel("Calls per minute").fill("10");
  await limits.getByRole("button", { name: "Save limit" }).click();
  await expect(limits.locator("[data-limit='agent:critique']")).toContainText("10");
  await limits.getByRole("button", { name: "Edit limit critique" }).click();
  await limits.getByLabel("Calls per minute").fill("");
  await limits.getByRole("button", { name: "Save limit" }).click();
  await expect(page.getByText("Limit removed: the default applies.")).toBeVisible();
  await expect(limits.locator("[data-limit='agent:critique']")).toHaveCount(0);

  // research domains: a bad name is refused, a good one is added and removed
  const domains = page.getByTestId("research-domains");
  await domains.getByLabel("Add a site").fill("not a domain");
  await domains.getByRole("button", { name: "Add" }).click();
  await expect(domains.locator(".field-err")).toContainText("not a domain name");
  await domains.getByLabel("Add a site").fill("commons.wikimedia.org");
  await domains.getByRole("button", { name: "Add" }).click();
  await expect(domains.getByText("commons.wikimedia.org", { exact: false })).toBeVisible();
  await domains.getByRole("button", { name: "Remove commons.wikimedia.org" }).click();
  await expect(domains.getByText("No sites added for this workspace.")).toBeVisible();

  await director.ctx.close();
  await producer.ctx.close();

  // a client sees no banner even while paused, and not the page
  await page.locator("[data-switch='research']").getByRole("switch", { name: "Research running" }).click();
  await expect(page.getByTestId("agents-paused-banner")).toContainText("Paused: Research");
  const client = await join(page, browser, baseURL, "client", "Cleo Client", mail("ag-client"));
  await client.page.goto("/settings/agents");
  await expect(client.page.getByTestId("empty-state").getByText("Only the workspace owner and producers see the agents")).toBeVisible();
  await expect(client.page.getByTestId("agents-paused-banner")).toHaveCount(0);
  await client.ctx.close();
  await page.locator("[data-switch='research']").getByRole("switch", { name: "Research running" }).click();
  await expect(page.getByTestId("agents-paused-banner")).toHaveCount(0);

  // a guest is sent to sign in; the API refuses them
  const gctx = await browser.newContext({ baseURL });
  const guest = await gctx.newPage();
  await guest.goto("/settings/agents");
  await expect(guest).toHaveURL(/\/signin\?next=/);
  expect((await guest.request.get("/api/agents/calls")).status()).toBe(401);
  await gctx.close();
});
