// SPDX-License-Identifier: AGPL-3.0-or-later
import { writeFileSync } from "node:fs";
import path from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { csrf, newProject, setModel, signUp } from "./gen-helpers";
import { addToProject, chooseKeyframe, join, projectWithDrafts } from "./review-helpers";

// copilot-and-mcp web: the copilot drawer (5.1), action cards (5.2), MCP through the web origin (6.2) and
// Settings → Connect Claude (7.1). Needs the API behind /api and a worker (pools llm, gen) with the fake model
// adapter reading STUDIO_FAKE_REPLIES = the file named by E2E_FAKE_REPLIES: the fake copilot answers with
// whatever the test writes there (it keys replies by feature only). Only the mock provider makes pictures.

const REPLIES = process.env.E2E_FAKE_REPLIES || path.resolve(__dirname, "../../../recordings/lsweb-fake-replies.json");
const stamp = Date.now();
const mail = (who: string) => `cm-${who}-${stamp}@example.com`;

interface Answer {
  say: string;
  proposals?: { tool: string; args: Record<string, unknown> }[];
  citations?: { pack: string; entry_id: string }[];
}
/** What the fake copilot says next (no reads: it answers in one step). */
function copilotSays(a: Answer) {
  writeFileSync(REPLIES, JSON.stringify({ copilot: { data: { say: a.say, read_calls: [], proposals: a.proposals ?? [], citations: a.citations ?? [] } } }));
}
test.afterAll(() => writeFileSync(REPLIES, "{}"));

async function ask(page: Page, text: string) {
  const drawer = page.getByTestId("copilot");
  await drawer.getByLabel("Message the copilot").fill(text);
  await drawer.getByRole("button", { name: "Send" }).click();
}

async function stages(req: APIRequestContext, projectId: string): Promise<{ id: string; name: string }[]> {
  return (await req.get(`/api/projects/${projectId}/stages`)).json();
}

const MCP_HEADERS = { "content-type": "application/json", accept: "application/json, text/event-stream", "mcp-protocol-version": "2025-06-18" };
const rpc = (method: string, params: object, id = 1) => ({ jsonrpc: "2.0", id, method, params });

test("5.1 the copilot answers on the board with a link; a client has no copilot", async ({ page, browser, baseURL }) => {
  test.setTimeout(120_000);
  await signUp(page, "Pia Producer", mail("producer"));
  const projectId = await newProject(page, `The Count ${stamp}`);
  await page.goto(`/p/${projectId}/board`);
  await page.getByRole("button", { name: "Copilot" }).click();
  const drawer = page.getByTestId("copilot");
  await expect(drawer.getByTestId("copilot-context")).toContainText("board");
  await expect(drawer.getByTestId("copilot-context")).toContainText("model:");
  copilotSays({ say: `Three things need you. Start with the [board](/p/${projectId}/board), then the premise.` });
  await drawer.getByRole("button", { name: "What's next?" }).click(); // a suggestion chip
  await expect(drawer.locator(".msg.you").last()).toHaveText("What's next?");
  const answer = drawer.getByTestId("copilot-answer").last();
  await expect(answer).toContainText("Three things need you.", { timeout: 60_000 });
  await expect(answer.getByRole("link", { name: "board" })).toHaveAttribute("href", `/p/${projectId}/board`);
  await page.screenshot({ path: "../../recordings/lsweb-playwright/copilot-board.png" });
  // links in model output: only same-origin app paths become links (no `/\\host`, `//host` or external URLs)
  copilotSays({ say: "Try [one](/\\evil.example/x), [two](//evil.example), [three](https://evil.example) or [four](javascript:alert(1)) or the [desk](/)." });
  await ask(page, "Where next?");
  const hostile = drawer.getByTestId("copilot-answer").last();
  await expect(hostile).toContainText("or the desk.", { timeout: 60_000 });
  await expect(hostile.getByRole("link")).toHaveCount(1);
  await expect(hostile.getByRole("link", { name: "desk" })).toHaveAttribute("href", "/");
  // the drawer and its conversation survive a page change
  await page.goto(`/p/${projectId}`);
  await expect(page.getByTestId("copilot").getByTestId("copilot-answer").first()).toContainText("Three things need you.");

  // a client: no Copilot button, and the API refuses them
  const cli = await join(page, browser, baseURL, "client", "Cleo Client", mail("client"));
  await addToProject(page, projectId, cli.userId, "client");
  const perms = cli.page.waitForResponse((r) => r.url().includes("/api/me/permissions") && r.ok());
  await cli.page.goto(`/p/${projectId}`);
  await perms; // the shell knows the client's rights before we look for the button
  await expect(cli.page.getByRole("link", { name: "Settings", exact: true })).toBeVisible();
  await expect(cli.page.getByRole("button", { name: "Copilot" })).toHaveCount(0);
  const r = await cli.page.request.post("/api/copilot/threads", { headers: await csrf(cli.page.request), data: { project_id: projectId } });
  expect(r.status()).toBe(403);
  await cli.ctx.close();

  // signed out: no conversation
  const anon = await browser.newContext({ baseURL });
  expect((await anon.request.post("/api/copilot/threads", { data: {} })).status()).toBe(401);
  await anon.close();
});

test("5.2 action cards: a task moves only on Confirm, a paid final waits for Confirm, a citation opens its entry", async ({ page }) => {
  test.setTimeout(240_000);
  await signUp(page, "Ida Director", mail("director"));
  const shot = await projectWithDrafts(page, `Frames ${stamp}`, 1);
  const { projectId, shotId } = shot;
  const req = page.request;
  const h = await csrf(req);
  const [first, second] = await stages(req, projectId);
  const task = await (await req.post(`/api/projects/${projectId}/tasks`, { headers: h, data: { title: "Lock Mira's plate", stage_id: first.id } })).json();

  // move a task: a card, nothing changes until Confirm, then the board shows it moved
  await page.goto(`/p/${projectId}/board`);
  await expect(page.getByRole("region", { name: first.name }).getByTestId("task-card").filter({ hasText: "Lock Mira's plate" })).toBeVisible();
  await page.getByRole("button", { name: "Copilot" }).click();
  copilotSays({ say: `I can move it to ${second.name}.`, proposals: [{ tool: "move_task", args: { task_id: task.id, stage_id: second.id } }] });
  await ask(page, `Move "Lock Mira's plate" to ${second.name}`);
  const card = page.locator('[data-testid="copilot-action"][data-tool="move_task"]').first();
  await expect(card).toHaveAttribute("data-status", "proposed", { timeout: 60_000 });
  await expect(card).toContainText(task.id); // the inputs
  expect((await (await req.get(`/api/projects/${projectId}/tasks`)).json()).find((t: { id: string }) => t.id === task.id).stage_id).toBe(first.id);
  await card.getByRole("button", { name: "Confirm" }).click();
  await expect(card).toHaveAttribute("data-status", "done");
  await expect(page.getByRole("region", { name: second.name }).getByTestId("task-card").filter({ hasText: "Lock Mira's plate" })).toBeVisible();

  // a dismissed card does nothing
  copilotSays({ say: "Back it goes?", proposals: [{ tool: "move_task", args: { task_id: task.id, stage_id: first.id } }] });
  await ask(page, `Move it back to ${first.name}`);
  const back = page.locator('[data-testid="copilot-action"][data-tool="move_task"]').last();
  await expect(back).toHaveAttribute("data-status", "proposed", { timeout: 60_000 });
  await back.getByRole("button", { name: "Dismiss" }).click();
  await expect(back).toHaveAttribute("data-status", "dismissed");
  await expect(page.getByRole("region", { name: second.name }).getByTestId("task-card").filter({ hasText: "Lock Mira's plate" })).toBeVisible();

  // a paid final keyframe: the card carries the quote; nothing runs until Confirm
  await chooseKeyframe(req, shotId, shot.keyframes[0].id);
  await setModel(req, projectId, "keyframe_final", "mock:image", { mock_price_usd: 0.25 });
  await page.goto(`/p/${projectId}/shots/${shotId}`);
  copilotSays({ say: "Here is the quote for the final.", proposals: [{ tool: "generate_final_keyframe", args: { shot_id: shotId } }] });
  await ask(page, "Render the final keyframe");
  const spend = page.locator('[data-testid="copilot-action"][data-tool="approve_quote"]');
  await expect(spend).toHaveAttribute("data-status", "proposed", { timeout: 60_000 });
  await expect(spend.getByTestId("copilot-price")).toHaveText("$0.25");
  await expect(spend.getByTestId("copilot-quote")).toContainText("mock:image");
  await expect(spend.getByTestId("copilot-quote")).toContainText("Nothing runs until you confirm.");
  await page.screenshot({ path: "../../recordings/lsweb-playwright/copilot-quote.png" });
  const finals = async () => ((await (await req.get(`/api/shots/${shotId}/keyframes`)).json()) as { tier?: string; kind?: string }[]).filter((k) => (k.tier ?? k.kind) === "final").length;
  expect(await finals()).toBe(0);
  await spend.getByRole("button", { name: "Confirm, $0.25" }).click();
  await expect(spend).toHaveAttribute("data-status", "done");
  await expect.poll(finals, { timeout: 60_000 }).toBe(1); // the mock job ran only after the yes

  // a citation links to its pack entry
  copilotSays({ say: "For a close-up, keep the eyes in the top third.", citations: [{ pack: "scenarios", entry_id: "character-close-up" }, { pack: "scenarios", entry_id: "no-such-entry" }] });
  await ask(page, "Which model for a close-up?");
  const cites = page.getByTestId("copilot-citations").last();
  await expect(cites.getByRole("link")).toHaveCount(1, { timeout: 60_000 }); // the made-up entry is dropped
  await cites.getByRole("link", { name: "Character close-up" }).click();
  await expect(page).toHaveURL(/\/packs\/scenarios\/character-close-up$/);
});

test("6.2 and 7.1 a token from Connect Claude lists tools through the web origin, shows its call, and stops on revoke", async ({ page, browser, baseURL }) => {
  test.setTimeout(120_000);
  await signUp(page, "Oli Owner", mail("owner"));
  await page.goto("/settings");
  await page.getByRole("link", { name: "Connect Claude" }).click();
  await expect(page).toHaveURL(/\/settings\/connect$/);
  await expect(page.getByTestId("no-tokens")).toBeVisible();
  await page.getByRole("button", { name: "New token" }).click();
  const form = page.getByTestId("new-token");
  await form.getByLabel("Name").fill("Laptop");
  await expect(form.getByRole("checkbox", { name: "Read" })).toBeChecked();
  await expect(form.getByRole("checkbox", { name: "Generate" })).not.toBeChecked();
  await form.getByLabel("Expires").selectOption({ label: "In 30 days" });
  await form.getByRole("button", { name: "Make token" }).click();

  // shown once: the value, the Claude Code command and the Desktop block, all naming <web>/api/mcp
  const reveal = page.getByTestId("token-reveal");
  const value = (await reveal.getByTestId("token-value").textContent())!.trim();
  expect(value).toMatch(/^stu_/);
  await expect(reveal.getByTestId("claude-code")).toHaveText(`claude mcp add --transport http studio ${baseURL}/api/mcp --header "Authorization: Bearer ${value}"`);
  await expect(reveal.getByTestId("claude-desktop")).toContainText(`"url": "${baseURL}/api/mcp"`);
  await reveal.getByRole("button", { name: "I’ve stored it" }).click();
  const row = page.locator('[data-testid="tokens"] tr[data-token="Laptop"]');
  await expect(row).toHaveAttribute("data-state", "active");
  await expect(row).toContainText("read, write");
  await expect(row).toContainText(value.slice(0, 8));
  await page.reload();
  await expect(page.getByText(value)).toHaveCount(0); // never shown again
  expect(JSON.stringify(await (await page.request.get("/api/tokens")).json())).not.toContain(value);

  // test connection: no call yet
  await row.getByRole("button", { name: "Test connection" }).click();
  await expect(page.getByTestId("token-test").getByTestId("no-call")).toContainText("No call yet.");

  // 6.2: MCP through the web origin's /api rewrite, with the token only (no cookies)
  const claude = await browser.newContext({ baseURL });
  const auth = { ...MCP_HEADERS, authorization: `Bearer ${value}` };
  const init = await claude.request.post("/api/mcp", { headers: auth, data: rpc("initialize", { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "e2e", version: "0" } }) });
  expect(init.status(), await init.text()).toBe(200);
  const list = await claude.request.post("/api/mcp", { headers: { ...auth, ...(init.headers()["mcp-session-id"] ? { "mcp-session-id": init.headers()["mcp-session-id"] } : {}) }, data: rpc("tools/list", {}, 2) });
  expect(list.status()).toBe(200);
  const tools: { name: string; annotations?: { readOnlyHint?: boolean } }[] = (await list.json()).result.tools;
  const names = tools.map((t) => t.name);
  expect(names).toEqual(expect.arrayContaining(["create_project", "list_shots", "move_task"]));
  expect(tools.find((t) => t.name === "list_shots")?.annotations?.readOnlyHint).toBe(true);
  expect((await claude.request.post("/api/mcp", { headers: MCP_HEADERS, data: rpc("tools/list", {}) })).status()).toBe(401); // no token
  const who = await claude.request.get("/api/tokens/whoami", { headers: { authorization: `Bearer ${value}` } });
  expect(who.status()).toBe(200);
  expect((await who.json()).scopes).toEqual(["read", "write"]);

  // the test now shows that call
  await page.getByTestId("token-test").getByRole("button", { name: "Check again" }).click();
  await expect(page.getByTestId("last-call")).toHaveAttribute("data-tool", "whoami");
  await page.screenshot({ path: "../../recordings/lsweb-playwright/connect-test.png" });
  await page.getByTestId("token-test").getByRole("button", { name: "Close" }).click();

  // revoke: the next call is 401
  await row.getByRole("button", { name: "Revoke" }).click();
  await expect(row).toHaveAttribute("data-state", "revoked");
  expect((await claude.request.get("/api/tokens/whoami", { headers: { authorization: `Bearer ${value}` } })).status()).toBe(401);
  expect((await claude.request.post("/api/mcp", { headers: auth, data: rpc("tools/list", {}) })).status()).toBe(401);
  await claude.close();

  // a client in the workspace has no Connect Claude, and the API refuses them
  const cli = await join(page, browser, baseURL, "client", "Cal Client", mail("tokclient"));
  await cli.page.goto("/settings");
  await expect(cli.page.getByRole("link", { name: "Connect Claude" })).toHaveCount(0);
  expect((await cli.page.request.post("/api/tokens", { headers: await csrf(cli.page.request), data: { name: "x", scopes: ["read"] } })).status()).toBe(403);
  await cli.page.goto("/settings/connect");
  await expect(cli.page.getByTestId("empty-state")).toContainText("for the production team");
  await cli.ctx.close();
});
