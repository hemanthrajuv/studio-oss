// SPDX-License-Identifier: AGPL-3.0-or-later
import { execFileSync } from "node:child_process";
import path from "node:path";
import { expect, test, type Browser, type Page } from "@playwright/test";

// people-and-roles (group 5). Needs the API behind the web app's /api rewrite, on the dev database.
// Each run makes fresh accounts, so the flows never depend on what is already in the database.

const stamp = `${Date.now()}-${Math.floor(Math.random() * 1e6)}`;
const password = "correct horse battery";
const mail = (who: string) => `e2e-${who}-${stamp}@studio.test`;
const API_DIR = path.resolve(__dirname, "../../api");

// 8x8 red and blue PNGs
const RED = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAEklEQVR4nGP4z8CAFWEXHbQSACj/P8Fu7N9hAAAAAElFTkSuQmCC",
  "base64",
);
const BLUE = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAEElEQVR4nGNgYPiPAw0pCQCpcD/BFMrqcwAAAABJRU5ErkJggg==",
  "base64",
);

test.describe.configure({ mode: "serial" });

async function signUp(page: Page, name: string, email: string) {
  await page.goto("/signup");
  await page.getByLabel("Your name").fill(name);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: new RegExp(`, ${name.split(" ")[0]}\\.$`) })).toBeVisible();
}

/** A second, independent browser (own cookies): the invitee. */
async function stranger(browser: Browser, baseURL: string | undefined) {
  const ctx = await browser.newContext({ baseURL });
  return { ctx, page: await ctx.newPage() };
}

/** Create a link invitation from Settings or Team and return the accept URL shown to the inviter. */
async function inviteByLink(page: Page, role: string, opts: { from?: "settings" | "team"; uses?: number } = {}) {
  await page.goto(opts.from === "team" ? "/team" : "/settings");
  await page.getByRole("button", { name: opts.from === "team" ? "Invite" : "Invite people", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Invite people" });
  await dialog.getByLabel("Role").selectOption({ label: role });
  if (opts.uses) await dialog.getByLabel("Uses").fill(String(opts.uses));
  await dialog.getByRole("button", { name: "Create link" }).click();
  const link = await dialog.getByLabel("Invitation link").inputValue();
  expect(link).toMatch(/\/invite\/[A-Za-z0-9_-]{20,}$/);
  await dialog.getByRole("button", { name: "Done" }).click();
  return new URL(link).pathname;
}

/** Accept through the link as a brand-new person: sign up from the invitation page, land in the workspace. */
async function joinAsNew(page: Page, path: string, name: string, email: string) {
  await page.goto(path);
  await page.getByRole("link", { name: "Create an account" }).click();
  await page.getByLabel("Your name").fill(name);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  // sign-up, back to the invitation, accept, then the desk: several requests and navigations
  await expect(page).toHaveURL(/\/$/, { timeout: 20_000 });
  await expect(page.getByRole("heading", { name: new RegExp(`, ${name.split(" ")[0]}\\.$`) })).toBeVisible();
}

/** Run a short Python snippet against the dev database (seeding what the UI cannot make). */
function py(code: string): string {
  return execFileSync("uv", ["run", "--quiet", "python", "-c", code], { cwd: API_DIR, encoding: "utf8" }).trim();
}

const owner = { name: "Olive Owner", email: mail("owner") };

test("5.1 a fresh solo account sees no Team entry and sees Invite people in settings", async ({ page }) => {
  await signUp(page, owner.name, owner.email);
  const sections = page.getByRole("navigation", { name: "Sections" });
  await expect(sections.getByRole("link", { name: "Desk" })).toBeVisible();
  await expect(sections.getByRole("link", { name: "Team" })).toHaveCount(0);
  await expect(sections.getByRole("link", { name: "Spend" })).toHaveCount(0);

  await page.getByRole("link", { name: "Settings" }).click();
  await expect(page).toHaveURL(/\/settings$/);
  await expect(page.getByRole("button", { name: "Invite people" })).toBeVisible();
  await expect(sections.getByRole("link", { name: "Team" })).toHaveCount(0);
});

test("5.2 owner invites by link as artist, the invitee signs up through it and shows in the team", async ({ page, browser, baseURL }) => {
  await page.goto("/signin");
  await page.getByLabel("Email").fill(owner.email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: /, Olive\.$/ })).toBeVisible();

  const path = await inviteByLink(page, "Artist");
  // one pending invitation: the workspace is now a team
  await expect(page.getByRole("navigation", { name: "Sections" }).getByRole("link", { name: "Team" })).toBeVisible();

  const { ctx, page: ana } = await stranger(browser, baseURL);
  await joinAsNew(ana, path, "Ana Artist", mail("artist"));
  // landed in the inviting workspace (it is the active one) as an artist
  await ana.getByRole("navigation", { name: "Sections" }).getByRole("link", { name: "Team" }).click();
  const anaRow = ana.getByTestId("members").locator(`tr[data-member="${mail("artist")}"]`);
  await expect(anaRow.getByTestId("role")).toHaveText("Artist");
  await expect(ana.getByTestId("members").locator(`tr[data-member="${owner.email}"]`)).toBeVisible();
  // an artist cannot invite or change roles
  await expect(ana.getByRole("button", { name: "Invite", exact: true })).toHaveCount(0);
  await ctx.close();

  await page.getByRole("navigation", { name: "Sections" }).getByRole("link", { name: "Team" }).click();
  const row = page.getByTestId("members").locator(`tr[data-member="${mail("artist")}"]`);
  await expect(row).toBeVisible();
  await expect(row.getByRole("combobox", { name: "Role of Ana Artist" })).toHaveValue("artist");
});

/** The id of the invitation behind an accept path, read through the inviter's own session. */
async function invitationId(page: Page, acceptPath: string): Promise<string> {
  const list: { id: string; link: string | null }[] = await (await page.request.get("/api/invitations")).json();
  const hit = list.find((i) => i.link && new URL(i.link, "http://x").pathname === acceptPath);
  expect(hit, "invitation listed").toBeTruthy();
  return hit!.id;
}

/** Move an invitation's expiry into the past (the API only allows expiries at least 5 minutes ahead). */
async function expire(page: Page, id: string) {
  const me = await (await page.request.get("/api/auth/me")).json();
  const company = me.workspace.company_id as string;
  const out = py(`
from sqlalchemy import text
from studio.db import owner_session
with owner_session() as s:
    s.execute(text("select set_config('app.company_id', :c, true)"), {"c": "${company}"})
    n = s.execute(text("update invitations set expires_at = now() - interval '1 day' where id = :i"), {"i": "${id}"}).rowcount
    s.commit()
    print(n)
`);
  expect(out.split("\n").pop()).toBe("1");
}

test("5.3 a signed-in person accepts with one click; an expired invitation says so", async ({ page, browser, baseURL }) => {
  await page.goto("/signin");
  await page.getByLabel("Email").fill(owner.email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: /, Olive\.$/ })).toBeVisible();

  // someone who already has a workspace of their own
  const { ctx, page: ed } = await stranger(browser, baseURL);
  await signUp(ed, "Eddie Editor", mail("editor"));
  await expect(ed.getByLabel("Organisation")).toHaveCount(0);

  const path = await inviteByLink(page, "Editor", { from: "team" });
  await ed.goto(path);
  await expect(ed.getByRole("heading", { name: /^Join / })).toBeVisible();
  await expect(ed.getByText(/invited as/)).toContainText("editor");
  await expect(ed.getByText(`Signed in as ${mail("editor")}`)).toBeVisible();
  await ed.getByRole("button", { name: "Accept invitation" }).click();
  await expect(ed).toHaveURL(/\/$/);
  // both workspaces kept; the inviting one is active
  const orgs = ed.getByLabel("Organisation");
  await expect(orgs).toBeVisible();
  expect(await orgs.locator("option").count()).toBe(2);
  await ed.getByRole("navigation", { name: "Sections" }).getByRole("link", { name: "Team" }).click();
  await expect(ed.getByTestId("members").locator(`tr[data-member="${mail("editor")}"]`).getByTestId("role")).toHaveText("Editor");

  // an invitation past its expiry: told so, nothing joined
  const late = await inviteByLink(page, "Reviewer", { from: "team" });
  await expire(page, await invitationId(page, late));
  await ed.goto(late);
  const ended = ed.getByTestId("invite-ended");
  await expect(ended).toHaveAttribute("data-reason", "expired");
  await expect(ended.getByRole("alert")).toHaveText(/has expired/);
  await expect(ed.getByRole("button", { name: "Accept invitation" })).toHaveCount(0);
  await ctx.close();
});

async function signIn(page: Page, email: string) {
  await page.goto("/signin");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/$/);
}

/** Create a project through the API with the page's own session (CSRF token from /auth/me). */
async function newProject(page: Page, title: string): Promise<string> {
  const me = await (await page.request.get("/api/auth/me")).json();
  const r = await page.request.post("/api/projects", {
    data: { title },
    headers: { "X-CSRF-Token": me.csrf_token, Origin: new URL(page.url()).origin },
  });
  expect(r.status()).toBe(201);
  return (await r.json()).id as string;
}

test("5.4 a producer shares one asset with a client, who sees only that, until it is revoked", async ({ page, browser, baseURL }) => {
  await signIn(page, owner.email);
  const producerLink = await inviteByLink(page, "Producer", { from: "team" });
  const { ctx: pctx, page: pat } = await stranger(browser, baseURL);
  await joinAsNew(pat, producerLink, "Pat Producer", mail("producer"));

  // the producer brings in the client
  const clientLink = await inviteByLink(pat, "Client", { from: "team" });
  const { ctx: cctx, page: cleo } = await stranger(browser, baseURL);
  await joinAsNew(cleo, clientLink, "Cleo Client", mail("client"));

  // the producer makes a project with two stills
  const id = await newProject(pat, `Client Cut ${stamp}`);
  await pat.goto(`/p/${id}/assets`);
  await pat.getByLabel("Upload files").setInputFiles([
    { name: "red.png", mimeType: "image/png", buffer: RED },
    { name: "blue.png", mimeType: "image/png", buffer: BLUE },
  ]);
  await expect(pat.getByTestId("assets").locator("figure")).toHaveCount(2);

  // before being added, the client cannot see the project at all
  await cleo.goto(`/p/${id}/assets`);
  await expect(cleo.getByText("This project does not exist, or you cannot see it.")).toBeVisible();

  // add the client to the project and share one still
  await pat.getByRole("navigation", { name: "Project" }).getByRole("link", { name: "Members" }).click();
  const panel = pat.getByTestId("project-members");
  await panel.getByLabel("Person to add").selectOption({ label: "Cleo Client (client)" });
  await panel.getByLabel("Project role").selectOption("client");
  await panel.getByRole("button", { name: "Add" }).click();
  const row = panel.locator(`li[data-project-member="${mail("client")}"]`);
  await expect(row).toBeVisible();
  await row.getByRole("button", { name: "Share items…" }).click();
  const share = pat.getByRole("dialog", { name: "Share with Cleo Client" });
  await share.getByLabel("red.png").check();
  await share.getByRole("button", { name: "Share" }).click();
  await expect(row.getByTestId("shares")).toContainText("red.png");

  // the client sees the project and only the shared still, and cannot upload
  await cleo.goto(`/p/${id}/assets`);
  const sheet = cleo.getByTestId("assets");
  await expect(sheet.locator("figure")).toHaveCount(1);
  await expect(sheet.getByRole("img", { name: "red.png" })).toBeVisible();
  await expect(cleo.getByLabel("Upload files")).toHaveCount(0);
  await expect(cleo.getByRole("button", { name: "Run a demo job" })).toHaveCount(0);

  // revoke: gone on the client's next look
  await row.getByRole("button", { name: "Revoke red.png" }).click();
  await expect(row.getByText("Nothing shared yet.")).toBeVisible();
  await cleo.reload();
  await expect(cleo.getByTestId("empty-state")).toBeVisible();
  await expect(cleo.getByRole("img", { name: "red.png" })).toHaveCount(0);

  await pctx.close();
  await cctx.close();
});

test("5.5 owner exports CSV after a seeded fake model call: header and one row", async ({ page }) => {
  const solo = { name: "Sol Owner", email: mail("spend") };
  await signUp(page, solo.name, solo.email);
  const id = await newProject(page, `Ledger ${stamp}`);
  const me = await (await page.request.get("/api/auth/me")).json();

  // one model call through the real gateway with the fake adapter: a model_calls row and its usage entry
  py(`
import os
os.environ["STUDIO_LLM_ADAPTER"] = "fake"
from studio.config import get_settings
get_settings.cache_clear()
from studio.llm import gateway
gateway.complete(feature="e2e.seed", system="You are a test.", prompt="Say hello.", model="fake-model",
                 company_id="${me.workspace.company_id}", project_id="${id}", user_id="${me.user.id}")
`);

  // solo: Spend is reached from Settings, and there is no by-person grouping
  await page.getByRole("link", { name: "Settings" }).click();
  await page.getByRole("link", { name: "Open spend" }).click();
  await expect(page).toHaveURL(/\/spend$/);
  const tabs = page.getByRole("tablist", { name: "Group by" });
  await expect(tabs.getByRole("tab")).toHaveText(["Project", "Model"]);
  await expect(page.getByTestId("spend").getByRole("cell", { name: `Ledger ${stamp}` })).toBeVisible();
  await tabs.getByRole("tab", { name: "Model" }).click();
  await expect(page.getByTestId("spend").getByRole("cell", { name: /fake-model/ })).toBeVisible();

  const [download] = await Promise.all([page.waitForEvent("download"), page.getByRole("link", { name: "Export CSV" }).click()]);
  const file = await download.path();
  const lines = (await import("node:fs")).readFileSync(file!, "utf8").trim().split(/\r?\n/);
  expect(lines[0]).toBe("time,person,project,source,provider,model,cost_usd,gpu_seconds,ok,ref");
  expect(lines).toHaveLength(2);
  expect(lines[1]).toContain(`Ledger ${stamp}`);
  expect(lines[1]).toContain("fake-model");
});
