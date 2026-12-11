// SPDX-License-Identifier: AGPL-3.0-or-later
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

// projects-and-board web flows (tasks 7.1-7.5). Needs the API behind /api started with
// STUDIO_E2E_FAKES=1, which gives the premise stage a checklist (when none ships) and a fake gate requirement
// ("[hold]" in the title keeps it unmet). Fresh accounts per run.

const stamp = `${Date.now()}-${Math.floor(Math.random() * 1e6)}`;
const password = "correct horse battery";

async function signUp(page: Page, name: string, email: string) {
  await page.goto("/signup");
  await page.getByLabel("Your name").fill(name);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: new RegExp(`, ${name.split(" ")[0]}\\.$`) })).toBeVisible();
}

async function signIn(page: Page, email: string) {
  await page.goto("/signin");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).not.toHaveURL(/\/signin/); // the session cookie is set before we navigate on
}

async function newProject(page: Page, title: string) {
  await page.getByRole("button", { name: "New project" }).first().click();
  const dialog = page.getByRole("dialog", { name: "New project" });
  await dialog.getByLabel("Working title").fill(title);
  await dialog.getByRole("button", { name: "Create project" }).click();
  await expect(page).toHaveURL(/\/p\/[0-9a-f-]+$/);
  await expect(page.getByTestId("desk")).toBeVisible();
  return page.url().split("/p/")[1];
}

/** CSRF token for direct API calls made with the page's cookies. */
async function csrf(req: APIRequestContext): Promise<Record<string, string>> {
  const me = await (await req.get("/api/auth/me")).json();
  return { "X-CSRF-Token": me.csrf_token };
}

test.describe.configure({ mode: "serial" });

const solo = { name: "Mira Solo", email: `solo-${stamp}@studio.test` };
let projectId = "";

test("7.1 a solo maker creates a project with only a title and lands on its desk", async ({ page }) => {
  await signUp(page, solo.name, solo.email);
  await page.getByRole("button", { name: "New project" }).first().click();
  const dialog = page.getByRole("dialog", { name: "New project" });
  // solo: no template or approver questions up front; templates wait under "More options"
  await expect(dialog.getByText("More options")).toBeVisible();
  await expect(dialog.locator("details.more-options")).not.toHaveAttribute("open", "");
  await expect(dialog.getByRole("radio").first()).toBeHidden();
  await dialog.getByLabel("Working title").fill("Night Shift");
  await dialog.getByRole("button", { name: "Create project" }).click();

  await expect(page).toHaveURL(/\/p\/[0-9a-f-]+$/);
  projectId = page.url().split("/p/")[1];
  await expect(page.getByTestId("desk")).toBeVisible();
  const rail = page.getByRole("list", { name: "Stages" });
  await expect(rail.getByRole("listitem")).toHaveText(
    ["Premise", "Script", "Breakdown", "Pre-production", "References", "Generation", "Review", "Edit", "Delivery"].map((n) => new RegExp(`^${n}`)),
  );
  await expect(page.getByTestId("next-step")).toBeVisible();

  // home lists it with its stage
  await page.getByRole("link", { name: "Desk", exact: true }).first().click();
  await expect(page.getByTestId("project-folder").filter({ hasText: "Night Shift" })).toBeVisible();
});

test("7.2 gate panel: tick every box and pass, then approve anyway with an open box", async ({ page }) => {
  await signIn(page, solo.email);
  await page.goto(`/p/${projectId}`);

  // a fake requirement holds the gate while the title says [hold]
  const req = page.request;
  await req.patch(`/api/projects/${projectId}`, { data: { title: "Night Shift [hold]" }, headers: await csrf(req) });
  await page.reload();
  let gate = page.getByTestId("gate-panel");
  await expect(gate.getByText("Fake requirement: project title contains [hold]")).toBeVisible();
  await expect(gate.getByRole("button", { name: /^Pass Gate A/ })).toBeDisabled();
  await req.patch(`/api/projects/${projectId}`, { data: { title: "Night Shift" }, headers: await csrf(req) });
  await page.reload();
  gate = page.getByTestId("gate-panel");
  await expect(gate.getByRole("button", { name: /^Pass Gate A/ })).toBeVisible(); // loaded before we look for absences
  await expect(gate.getByText(/Fake requirement/)).toHaveCount(0);

  const boxes = gate.getByRole("checkbox");
  await expect(boxes.first()).toBeVisible();
  expect(await boxes.count()).toBeGreaterThan(1);
  for (const box of await boxes.all()) await box.check();
  await gate.getByRole("button", { name: /^Pass Gate A/ }).click();
  await expect(page.getByRole("list", { name: "Stages" }).getByRole("listitem").first()).toHaveAttribute("data-state", "passed");

  // open Gate A again from the rail, reopen it, untick a box and approve anyway
  await page.getByRole("list", { name: "Stages" }).getByRole("button", { name: /Premise/ }).click();
  gate = page.getByTestId("gate-panel");
  await expect(gate.getByText("Passed", { exact: true })).toBeVisible();
  await gate.getByRole("button", { name: "Reopen" }).click();
  const reopen = page.getByRole("dialog", { name: "Reopen Gate A" });
  await reopen.getByLabel("Reason").fill("ending changes");
  await reopen.getByRole("button", { name: "Reopen" }).click();
  await expect(gate.getByText("Open", { exact: true })).toBeVisible();

  const last = gate.getByRole("checkbox").last();
  const lastLabel = (await gate.locator(".checks li").last().locator("span").first().textContent())!.trim();
  await last.uncheck();
  await gate.getByRole("button", { name: /^Pass Gate A/ }).click();
  const anyway = page.getByRole("dialog", { name: "Approve anyway" });
  await expect(anyway.getByRole("listitem").filter({ hasText: lastLabel })).toBeVisible();
  await anyway.getByRole("button", { name: "Approve anyway" }).click();
  await expect(anyway.getByRole("alert")).toBeVisible(); // a reason is required
  await anyway.getByLabel("Reason").fill("client deadline");
  await anyway.getByRole("button", { name: "Approve anyway" }).click();
  await page.getByRole("list", { name: "Stages" }).getByRole("button", { name: /Premise/ }).click();
  gate = page.getByTestId("gate-panel");
  await expect(gate.getByText("Passed anyway")).toBeVisible();
  await expect(gate.getByRole("list", { name: "Passes on record" })).toContainText("client deadline");
});

test("7.3 board: create a task, drag it to the next column, reload and it is still there", async ({ page }) => {
  await signIn(page, solo.email);
  await page.goto(`/p/${projectId}/board`);

  const premise = page.getByRole("region", { name: "Premise" });
  const script = page.getByRole("region", { name: "Script" });
  await premise.getByLabel("New task in Premise").fill("Write three loglines");
  await premise.getByLabel("New task in Premise").press("Enter");
  const card = premise.getByTestId("task-card").filter({ hasText: "Write three loglines" });
  await expect(card).toBeVisible();
  // solo: no assignee on the card or in the drawer
  await card.click();
  await expect(page.getByTestId("task-drawer").getByLabel("Assignee")).toHaveCount(0);
  await expect(page.getByTestId("task-drawer").getByTestId("task-approver")).toHaveCount(0);
  await page.getByTestId("task-drawer").getByRole("button", { name: "Cancel" }).click();

  const from = (await card.boundingBox())!;
  const to = (await script.boundingBox())!;
  await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2);
  await page.mouse.down();
  await page.mouse.move(from.x + from.width / 2 + 12, from.y + from.height / 2, { steps: 4 });
  await page.mouse.move(to.x + to.width / 2, to.y + 60, { steps: 20 });
  await page.mouse.up();
  await expect(script.getByTestId("task-card").filter({ hasText: "Write three loglines" })).toBeVisible();

  await page.reload();
  await expect(page.getByRole("region", { name: "Script" }).getByTestId("task-card").filter({ hasText: "Write three loglines" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Premise" }).getByTestId("task-card")).toHaveCount(0);
});

test("7.4 a producer assigns a task, the assignee's bell shows 1 and My tasks lists it first by date", async ({ browser }) => {
  const producerCtx = await browser.newContext();
  const artistCtx = await browser.newContext();
  const producer = await producerCtx.newPage();
  const artist = await artistCtx.newPage();

  await signUp(producer, "Paula Producer", `producer-${stamp}@studio.test`);
  const pidA = await newProject(producer, "Mine Rescue");

  // invite an artist by link and accept it in the second browser
  const inv = await producer.request.post("/api/invitations", {
    data: { kind: "link", role: "artist" },
    headers: await csrf(producer.request),
  });
  expect(inv.ok()).toBeTruthy();
  const link: string = (await inv.json()).link;
  await signUp(artist, "Ana Artist", `artist-${stamp}@studio.test`);
  await artist.goto(new URL(link, "http://x").pathname);
  await artist.getByRole("button", { name: /join|accept/i }).click();
  await expect(artist).toHaveURL(/\/$/);

  // two tasks for Ana: one undated, one due soon; the dated one comes first
  await producer.goto(`/p/${pidA}/board`);
  const col = producer.getByRole("region", { name: "Premise" });
  for (const t of ["Undated chore", "Lock Mira's face"]) {
    await col.getByLabel("New task in Premise").fill(t);
    await col.getByLabel("New task in Premise").press("Enter");
    await expect(col.getByTestId("task-card").filter({ hasText: t })).toBeVisible();
  }
  const assign = async (t: string, due: string) => {
    await col.getByTestId("task-card").filter({ hasText: t }).click();
    const drawer = producer.getByTestId("task-drawer");
    await expect(drawer.getByTestId("task-approver")).toContainText("Gate A approver"); // team mode shows who passes the gate
    await drawer.getByLabel("Assignee").selectOption({ label: "Ana Artist" });
    if (due) await drawer.getByLabel("Due").fill(due);
    await drawer.getByRole("button", { name: "Save" }).click();
    await expect(drawer).toHaveCount(0);
  };

  // one assignment: Ana's bell shows 1
  await assign("Undated chore", "");
  await artist.goto("/");
  await expect(artist.getByTestId("bell-count")).toHaveText("1");

  // a second, dated one: 2 unread, and reading one brings it back to 1
  await assign("Lock Mira's face", "2030-12-14");
  await artist.goto("/");
  await expect(artist.getByTestId("bell-count")).toHaveText("2");
  await artist.getByTestId("bell").click();
  await artist.getByRole("dialog", { name: "Notifications" }).getByRole("button").filter({ hasText: "Lock Mira's face" }).click();
  await artist.goto("/");
  await expect(artist.getByTestId("bell-count")).toHaveText("1");

  await artist.goto("/tasks");
  const rows = artist.getByTestId("my-task");
  await expect(rows).toHaveCount(2);
  await expect(rows.first()).toContainText("Lock Mira's face");
  await expect(rows.first()).toContainText("Mine Rescue");
  await expect(rows.nth(1)).toContainText("Undated chore");

  await producerCtx.close();
  await artistCtx.close();
});

test("7.5 rename Premise to Concept, set a budget, and see both in the activity", async ({ page }) => {
  await signIn(page, solo.email);

  await page.goto(`/p/${projectId}/settings/stages`);
  const name = page.getByLabel("Name of Premise");
  await name.fill("Concept");
  await page.getByRole("button", { name: "Rename" }).click();
  await expect(page.getByLabel("Name of Concept")).toBeVisible();
  await expect(page.locator('[data-testid="stage-row"][data-kind="premise"]')).toBeVisible();

  await page.getByRole("link", { name: "Desk", exact: true }).last().click();
  await expect(page.getByRole("list", { name: "Stages" }).getByRole("listitem").first()).toContainText("Concept");

  await page.goto(`/p/${projectId}/budget`);
  await page.getByLabel("Credits (USD)").fill("400");
  await page.getByLabel("GPU hours").fill("20");
  await page.getByRole("button", { name: "Save budget" }).click();
  const projectRow = page.locator('[data-testid="budget-row"][data-stage="project"]');
  await expect(projectRow).toContainText("$400");
  await expect(projectRow).toContainText("$0");
  await expect(page.getByTestId("budget-history")).toContainText("$400");

  await page.goto(`/p/${projectId}/activity`);
  const feed = page.getByTestId("activity-feed");
  await expect(feed).toContainText(/Concept/);
  await expect(feed).toContainText(/budget/i);
});
