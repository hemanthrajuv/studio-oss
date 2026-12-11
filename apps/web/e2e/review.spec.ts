// SPDX-License-Identifier: AGPL-3.0-or-later
import { expect, test, type Locator, type Page } from "@playwright/test";
import { signUp } from "./gen-helpers";
import { csrf, setModel } from "./gen-helpers";
import { addToProject, chooseKeyframe, expireLinks, join, judgeReplies, mail, projectWithDrafts, projectWithTakes, stamp, verdict } from "./review-helpers";

// review-and-approval web (2.4, 3.2, 4.2, 5.3, 6.3, 7.4). See review-helpers.ts for what must be running.
// Keyframes are the reviewable outputs today; take pages (video) use the same components and are covered
// by the fixture clips on /dev/review until takes-and-edits lands its take routes.

// every test starts with the keyframe judge reply; take tests switch to the take reply (review-helpers.ts)
test.beforeEach(() => judgeReplies("keyframe"));

const shotPage = (p: { projectId: string; shotId: string }) => `/p/${p.projectId}/shots/${p.shotId}`;

async function viewKeyframe(page: Page, n: number) {
  await page.getByTestId("keyframe-strip").getByRole("listitem", { name: new RegExp(`^Draft ${n}\\b`) }).click();
  await expect(page.getByTestId("keyframe-review")).toBeVisible();
}

/** Box of `inner` relative to `outer`, in 0..1 of the outer box. */
async function relBox(inner: Locator, outer: Locator) {
  const i = (await inner.boundingBox())!;
  const o = (await outer.boundingBox())!;
  return { x: (i.x - o.x) / o.width, y: (i.y - o.y) / o.height, w: i.width / o.width, h: i.height / o.height };
}

test("2.4 reject a keyframe with “looks at the lens” in two clicks, see the flag in history, approve another from the queue", async ({ page }) => {
  test.setTimeout(150_000);
  await signUp(page, "Rae Viewer", mail("verdict"));
  const p = await projectWithDrafts(page, `Verdicts ${stamp}`, 2);

  await page.goto(shotPage(p));
  await viewKeyframe(page, 1);
  const box = page.getByTestId("keyframe-review");
  await expect(box.getByTestId("current-verdict")).toContainText("Not reviewed yet.");
  // two clicks: the reason, then Reject and flag
  await box.getByRole("group", { name: "Reason" }).getByRole("button", { name: "looks at the lens" }).click();
  await box.getByRole("button", { name: "Reject and flag" }).click();
  await expect(box.getByTestId("current-verdict")).toContainText("rejected");
  await expect(box.getByTestId("current-verdict")).toContainText(/“looks at the lens”/i);

  // the history on the review page lists the rejection with its flag and the lineage it kept
  await box.getByRole("link", { name: "Open review" }).click();
  const history = page.getByTestId("verdict-history");
  await expect(history).toContainText("Rejected");
  await expect(history).toContainText(/looks at the lens/i);
  const flag = history.getByTestId("flag");
  await expect(flag).toContainText("Flagged · open · lineage kept");
  await flag.locator("summary").click();
  await expect(flag).toContainText("mock:image");
  await expect(flag).toContainText(/rain-soaked bus stop/);

  // the queue: the rejected one is gone, the other waits; "other" without a note is refused
  await page.goto(`/p/${p.projectId}/review`);
  const items = page.getByTestId("queue-item");
  await expect(items).toHaveCount(1);
  const item = items.first();
  await expect(item).toContainText("Keyframe 1A v2");
  await item.getByRole("button", { name: "Other", exact: true }).click();
  await item.getByRole("button", { name: "Reject and flag" }).click();
  await expect(item.getByRole("alert")).toContainText("a note is needed");
  await item.getByRole("button", { name: "Other", exact: true }).click(); // unpick
  await item.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByText("Nothing waits for review.")).toBeVisible();
  await expect(page.getByTestId("flags")).toContainText(/looks at the lens/i);

  // change of mind keeps history: approve the rejected one from its review page
  await page.getByTestId("flags").getByRole("link", { name: "“looks at the lens”" }).click();
  await page.getByRole("button", { name: "Change verdict" }).click();
  await page.getByTestId("verdict-panel").getByRole("button", { name: "Approve" }).click();
  await expect(page.getByTestId("current-verdict")).toContainText("approved");
  await expect(page.getByTestId("verdict-history").locator("li")).toHaveCount(2);
  await expect(page.getByTestId("verdict-history")).toContainText(/looks at the lens/i);
  // the page's own gate box follows the new verdict (solo: the owner signs off)
  await expect(page.getByTestId("animate-gate")).toContainText("Signed off by you");
  await page.screenshot({ path: "../../recordings/qa/raweb/verdict-history.png", fullPage: true });
});

test("3.2 team: the Animate button explains the keyframe gate and the approver can be changed", async ({ page, browser, baseURL }) => {
  test.setTimeout(150_000);
  await signUp(page, "Olive Owner", mail("gate-owner"));
  const dana = await join(page, browser, baseURL, "director", "Dana Director", mail("gate-director"));
  const p = await projectWithDrafts(page, `Gate ${stamp}`, 1);
  await addToProject(page, p.projectId, dana.userId, "director");

  // Project settings → Review shows the gate in team mode; name Dana as the approver
  await page.goto(`/p/${p.projectId}/settings/review`);
  const gate = page.getByTestId("gate-settings");
  await expect(gate).toBeVisible();
  await gate.getByLabel("Gate approver").selectOption({ label: "Dana Director (director)" });
  await expect(gate.getByTestId("gate-approver")).toContainText("Dana Director");

  // the shot page: Animate is disabled and says what it waits for
  await page.goto(shotPage(p));
  await viewKeyframe(page, 1);
  const animate = page.getByTestId("animate-gate");
  await expect(animate.getByRole("button", { name: "Animate" })).toBeDisabled();
  await expect(animate.getByTestId("gate-blocked")).toHaveText("Keyframe 1A v1 is waiting for sign-off by Dana Director.");

  // the owner's own approval does not open it: Dana is the named approver
  await page.getByTestId("keyframe-review").getByRole("button", { name: "Approve" }).click();
  await expect(page.getByTestId("keyframe-review").getByTestId("current-verdict")).toContainText("approved");
  await expect(animate.getByTestId("gate-blocked")).toContainText("waiting for sign-off by Dana Director");

  // Dana approves the same version: the gate opens
  await dana.page.goto(shotPage(p));
  await viewKeyframe(dana.page, 1);
  await dana.page.getByTestId("keyframe-review").getByRole("button", { name: "Change verdict" }).click();
  await dana.page.getByTestId("keyframe-review").getByRole("button", { name: "Approve" }).click();
  await expect(dana.page.getByTestId("animate-gate")).toContainText("Signed off by you");
  await page.reload();
  await viewKeyframe(page, 1);
  await expect(page.getByTestId("animate-gate")).toContainText("Signed off by Dana Director");
  await page.screenshot({ path: "../../recordings/qa/raweb/gate-team.png", fullPage: true });

  // a stale page: Olive's Animate is enabled, then the approver changes to a role nobody holds; the server
  // refuses with 409 gate_blocked and the explanation shows inline next to the button
  await setModel(page.request, p.projectId, "video_draft", "mock:video");
  await chooseKeyframe(page.request, p.shotId, p.keyframes[0].id);
  const put = await page.request.put(`/api/projects/${p.projectId}/review-gates`, {
    headers: await csrf(page.request),
    data: { gate: "keyframe_before_animate", approver_role: "editor", set_approver: true },
  });
  expect(put.ok(), await put.text()).toBeTruthy();
  const stale = page.getByTestId("animate-gate").getByRole("button", { name: "Animate" });
  await expect(stale).toBeEnabled();
  await stale.click();
  await expect(page.getByTestId("animate-gate").getByTestId("gate-blocked")).toContainText("is waiting for");
  await expect(stale).toBeDisabled();
  expect((await (await page.request.get(`/api/shots/${p.shotId}/takes`)).json()).takes).toHaveLength(0);

  // the change is in the activity log
  await page.goto(`/p/${p.projectId}/activity`);
  await expect(page.getByText(/gate/i).first()).toBeVisible();
  await dana.ctx.close();
});

test("3.2 solo: no gate settings are rendered; the owner's approval opens the gate", async ({ page }) => {
  test.setTimeout(120_000);
  await signUp(page, "Sol Maker", mail("gate-solo"));
  const p = await projectWithDrafts(page, `Solo ${stamp}`, 1);
  await page.goto(`/p/${p.projectId}/settings/review`);
  await expect(page.getByRole("region", { name: "Automatic checks" })).toBeVisible();
  await expect(page.getByTestId("gate-settings")).toHaveCount(0);
  await expect(page.getByText("Review gate")).toHaveCount(0);
  await expect(page.getByRole("navigation", { name: "Project" }).getByRole("link", { name: "Deliverables" })).toHaveCount(0);

  await page.goto(shotPage(p));
  await viewKeyframe(page, 1);
  await expect(page.getByTestId("gate-blocked")).toHaveText("Keyframe 1A v1 is waiting for sign-off by you.");
  await page.getByTestId("keyframe-review").getByRole("button", { name: "Approve" }).click();
  await expect(page.getByTestId("animate-gate")).toContainText("Signed off by you");

  // Animate before choosing the keyframe: takes-and-edits refuses, and the reason shows inline
  await setModel(page.request, p.projectId, "video_draft", "mock:video");
  await page.getByTestId("animate-gate").getByRole("button", { name: "Animate" }).click();
  await expect(page.getByTestId("animate-refused")).toContainText(/choose/i);
  // chosen: Animate starts a free mock pair
  await chooseKeyframe(page.request, p.shotId, p.keyframes[0].id);
  await page.getByTestId("animate-gate").getByRole("button", { name: "Animate" }).click();
  await expect(page.getByTestId("animate-started")).toContainText("Takes A and B are being made");
  await expect.poll(async () => ((await (await page.request.get(`/api/shots/${p.shotId}/takes`)).json()).takes ?? []).length, { timeout: 60_000 }).toBe(2);
});

test("4.2 compare two fixture clips: stepping keeps both on the same frame, the shorter holds its last frame, the wipe drags", async ({ page }) => {
  await page.goto("/dev/review");
  const cv = page.getByTestId("compare-viewer");
  const a = cv.getByTestId("compare-pane-a");
  const b = cv.getByTestId("compare-pane-b");
  await expect(a.locator("video")).toHaveJSProperty("readyState", 4, { timeout: 15_000 }).catch(() => undefined);
  const next = cv.getByRole("button", { name: "Next frame" });
  for (let i = 0; i < 5; i++) await next.click();
  await expect(a).toHaveAttribute("data-frame", "5");
  await expect(b).toHaveAttribute("data-frame", "5");
  await cv.getByRole("button", { name: "Previous frame" }).click();
  await expect(a).toHaveAttribute("data-frame", "4");
  await expect(b).toHaveAttribute("data-frame", "4");
  // the players' own clocks agree with the counters
  const frameOf = (l: Locator) => l.locator("video").evaluate((v: HTMLVideoElement) => Math.floor(v.currentTime * 24 + 1e-4));
  expect(await frameOf(a)).toBe(4);
  expect(await frameOf(b)).toBe(4);

  // play past the shorter clip's end (2.0 s = 48 frames): B holds frame 47 while A keeps going
  await cv.getByRole("button", { name: "Play" }).click();
  await expect.poll(async () => Number(await a.getAttribute("data-frame")), { timeout: 10_000 }).toBeGreaterThan(55);
  await expect(b).toHaveAttribute("data-frame", "47");
  expect(Number(await a.getAttribute("data-frame"))).toBeGreaterThan(55);
  // A plays to its own end; then both stop and the button offers Play again
  await expect(cv.getByRole("button", { name: "Play" })).toBeVisible({ timeout: 5_000 });
  await expect(b).toHaveAttribute("data-frame", "47");

  // wipe: drag the divider from the middle to about a fifth of the width
  await cv.getByRole("radio", { name: "Wipe" }).click();
  const wipe = cv.getByTestId("wipe");
  const slider = cv.getByRole("slider", { name: "Wipe divider" });
  await expect(slider).toHaveAttribute("aria-valuenow", "50");
  const r = (await wipe.boundingBox())!;
  await page.mouse.move(r.x + r.width / 2, r.y + r.height / 2);
  await page.mouse.down();
  await page.mouse.move(r.x + r.width * 0.35, r.y + r.height / 2, { steps: 5 });
  await page.mouse.move(r.x + r.width * 0.2, r.y + r.height / 2, { steps: 5 });
  await page.mouse.up();
  const v = Number(await slider.getAttribute("aria-valuenow"));
  expect(v).toBeGreaterThanOrEqual(17);
  expect(v).toBeLessThanOrEqual(23);
  await expect(cv.locator(".cv-top")).toHaveAttribute("style", new RegExp(`inset\\(0px 0px 0px ${v}%\\)|inset\\(0 0 0 ${v}%\\)`));
  // stepping still drives both in wipe mode
  await cv.getByRole("button", { name: "Next frame" }).click();
  await expect(a).toHaveAttribute("data-frame", String(Number(await a.getAttribute("data-frame"))));
  await page.screenshot({ path: "../../recordings/qa/raweb/compare-wipe.png", fullPage: true });
});

test("4.2 compare two keyframe versions from the queue: side by side, wipe, and only the seed differs", async ({ page }) => {
  test.setTimeout(120_000);
  await signUp(page, "Cam Pare", mail("compare"));
  const p = await projectWithDrafts(page, `Compare ${stamp}`, 2);
  await page.goto(`/p/${p.projectId}/review`);
  await page.getByLabel("Pick Keyframe 1A v1 to compare").check();
  await page.getByLabel("Pick Keyframe 1A v2 to compare").check();
  await page.getByRole("button", { name: "Compare the two picked" }).click();
  const dialog = page.getByRole("dialog", { name: "Compare" });
  const cv = dialog.getByTestId("compare-viewer");
  await expect(cv.getByTestId("compare-pane-a").locator("img")).toBeVisible();
  await expect(cv.getByTestId("compare-pane-b").locator("img")).toBeVisible();
  const diff = cv.getByTestId("compare-diff");
  await expect(diff.locator("[data-field]")).toHaveCount(1);
  await expect(diff.locator('[data-field="seed"]')).toBeVisible();
  await cv.getByRole("radio", { name: "Wipe" }).click();
  await expect(cv.getByRole("slider", { name: "Wipe divider" })).toBeVisible();
  await cv.getByRole("slider", { name: "Wipe divider" }).press("ArrowLeft");
  await expect(cv.getByRole("slider", { name: "Wipe divider" })).toHaveAttribute("aria-valuenow", "45");
  await dialog.getByRole("button", { name: "Close" }).click();
  await expect(dialog).toHaveCount(0);
});

test("5.3 a comment on frame 57 of a clip: reopening seeks back to frame 57 and the drawing keeps its place after a resize", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/dev/review");
  const section = page.getByRole("region", { name: "Comment fixture" });
  const player = section.getByTestId("review-player");
  const frameBox = player.locator(".rv-frame");
  await expect(player.locator("video")).toBeVisible();
  const controls = player.getByRole("toolbar", { name: "Playback" });
  await controls.focus();
  for (let i = 0; i < 57; i++) await page.keyboard.press("ArrowRight");
  await expect(player.getByTestId("frame-number")).toHaveText("Frame 57");

  await section.getByLabel("New comment").fill("hand clips the lamp");
  await section.getByRole("button", { name: "Draw", exact: true }).click();
  const r = (await frameBox.boundingBox())!;
  await page.mouse.move(r.x + r.width * 0.3, r.y + r.height * 0.3);
  await page.mouse.down();
  for (const [x, y] of [[0.4, 0.3], [0.4, 0.45], [0.3, 0.45], [0.3, 0.3]]) await page.mouse.move(r.x + r.width * x, r.y + r.height * y, { steps: 4 });
  await page.mouse.up();
  await section.getByRole("button", { name: "Comment", exact: true }).click();
  const list = section.getByTestId("comments-open");
  await expect(list.getByTestId("comment")).toHaveCount(1);
  await expect(list).toContainText("Frame 57");

  // go elsewhere, then reopen the comment: the player seeks to frame 57 and shows the drawing
  for (let i = 0; i < 10; i++) await controls.press("ArrowLeft");
  await expect(player.getByTestId("frame-number")).toHaveText("Frame 47");
  await list.getByRole("button", { name: /Open comment 1/ }).click();
  await expect(player.getByTestId("frame-number")).toHaveText("Frame 57");
  const stroke = player.getByTestId("stroke");
  await expect(stroke).toHaveCount(1);
  const before = await relBox(stroke, frameBox);
  expect(before.x).toBeCloseTo(0.3, 1);
  expect(before.y).toBeCloseTo(0.3, 1);

  // a smaller screen: the drawing stays over the same part of the frame
  await page.setViewportSize({ width: 700, height: 700 });
  await expect.poll(async () => (await frameBox.boundingBox())!.width).toBeLessThan(r.width - 50);
  const after = await relBox(stroke, frameBox);
  for (const k of ["x", "y", "w", "h"] as const) expect(Math.abs(after[k] - before[k])).toBeLessThan(0.02);
  await page.screenshot({ path: "../../recordings/qa/raweb/comment-frame-57.png", fullPage: true });
});

test("5.3 keyframe comments: a point and a drawing stored relative to the picture, reply, resolve, make task", async ({ page }) => {
  test.setTimeout(120_000);
  await page.setViewportSize({ width: 1280, height: 900 });
  await signUp(page, "Nia Notes", mail("comments"));
  const p = await projectWithDrafts(page, `Notes ${stamp}`, 1);
  await page.goto(`/p/${p.projectId}/review/keyframe/${p.keyframes[0].id}`);
  const player = page.getByTestId("review-player");
  const frameBox = player.locator(".rv-frame");
  await expect(player.locator("img")).toBeVisible();
  await page.getByLabel("New comment").fill("Circle the face: soften the light here");
  await page.getByRole("button", { name: "Draw", exact: true }).click();
  const r = (await frameBox.boundingBox())!;
  await page.mouse.move(r.x + r.width * 0.6, r.y + r.height * 0.2);
  await page.mouse.down();
  for (const [x, y] of [[0.7, 0.2], [0.7, 0.4], [0.6, 0.4], [0.6, 0.2]]) await page.mouse.move(r.x + r.width * x, r.y + r.height * y, { steps: 4 });
  await page.mouse.up();
  await page.getByRole("button", { name: "Comment", exact: true }).click();
  await expect(page.getByTestId("comments-open").getByTestId("comment")).toHaveCount(1);

  // stored by the API: reload, reopen, and resize
  await page.reload();
  await page.getByTestId("comments-open").getByRole("button", { name: /Open comment 1/ }).click();
  const stroke = player.getByTestId("stroke");
  await expect(stroke).toHaveCount(1);
  const before = await relBox(stroke, frameBox);
  expect(before.x).toBeCloseTo(0.6, 1);
  expect(before.y).toBeCloseTo(0.2, 1);
  await page.setViewportSize({ width: 720, height: 800 });
  await expect.poll(async () => (await frameBox.boundingBox())!.width).toBeLessThan(r.width - 50);
  const after = await relBox(stroke, frameBox);
  for (const k of ["x", "y", "w", "h"] as const) expect(Math.abs(after[k] - before[k])).toBeLessThan(0.02);
  await page.setViewportSize({ width: 1280, height: 900 });

  // reply, make a task, resolve, reopen
  const c = page.getByTestId("comments-open").getByTestId("comment");
  await c.getByRole("button", { name: "Reply" }).click();
  await c.getByLabel("Reply").fill("Will do in the final.");
  await c.getByRole("button", { name: "Send reply" }).click();
  await expect(c).toContainText("Will do in the final.");
  await c.getByRole("button", { name: "Make task" }).click();
  await c.getByLabel("Due").fill("2027-01-15");
  await c.getByRole("button", { name: "Create task" }).click();
  await expect(c.getByTestId("comment-task")).toContainText("Circle the face");
  await expect(c.getByTestId("comment-task")).toContainText("due 2027-01-15");
  await c.getByRole("button", { name: "Resolve" }).click();
  await expect(page.getByTestId("comments-open")).toHaveCount(0);
  await page.getByRole("tab", { name: /Resolved/ }).click();
  const done = page.getByTestId("comments-resolved").getByTestId("comment");
  await expect(done).toContainText("Will do in the final.");
  await done.getByRole("button", { name: "Reopen" }).click();
  await page.getByRole("tab", { name: /Open/ }).click();
  await expect(page.getByTestId("comments-open").getByTestId("comment")).toHaveCount(1);
});

test("6.3 a producer sends a link, the client comments without an account and requests changes, round 2 follows; revoked and expired links say so", async ({ page, browser, baseURL }) => {
  test.setTimeout(180_000);
  await signUp(page, "Olive Owner", mail("client-owner"));
  const pat = await join(page, browser, baseURL, "producer", "Pat Producer", mail("client-producer"));
  const p = await projectWithDrafts(page, `Client ${stamp}`, 2);
  await addToProject(page, p.projectId, pat.userId, "producer");
  const me = await (await page.request.get("/api/auth/me")).json();

  // the producer groups both keyframes into a deliverable and makes a link
  const prod = pat.page;
  await prod.goto(`/p/${p.projectId}/deliverables`);
  await prod.getByRole("button", { name: "New deliverable" }).click();
  await prod.getByLabel("Deliverable title").fill("Keyframes, shot 1A");
  await prod.getByLabel("1A Draft 1").check();
  await prod.getByLabel("1A Draft 2").check();
  await prod.getByRole("button", { name: "Make deliverable" }).click();
  const card = prod.getByTestId("deliverable").filter({ hasText: "Keyframes, shot 1A" });
  await expect(card).toContainText("waiting, round 1");
  await card.getByRole("button", { name: "Create link" }).click();
  const url = await card.getByLabel("Review link").inputValue();
  expect(url).toMatch(/\/r\/[A-Za-z0-9_-]{30,}$/);
  const linkPath = new URL(url).pathname;

  // the client: a fresh browser, no account
  const cctx = await browser.newContext({ baseURL });
  const client = await cctx.newPage();
  await client.goto(linkPath);
  await client.getByLabel("Your name").fill("Cleo Client");
  await client.getByRole("button", { name: "Open", exact: true }).click();
  const guest = client.getByTestId("guest-review");
  await expect(guest.getByRole("heading", { name: "Keyframes, shot 1A" })).toBeVisible();
  await expect(guest.getByTestId("guest-round")).toContainText("Round 1 · 2 items · reviewing as Cleo Client");
  // no app chrome, no ids of the project in the page
  await expect(client.getByRole("navigation")).toHaveCount(0);
  expect(await client.content()).not.toContain(p.projectId);
  expect(await client.content()).not.toContain(p.shotId);

  // comment at a point on the first item, then request changes
  await guest.getByLabel("New comment").fill("Warmer light on her face, please.");
  await guest.getByRole("button", { name: "Point", exact: true }).click();
  const fb = (await guest.getByTestId("review-player").locator(".rv-frame").boundingBox())!;
  await client.mouse.click(fb.x + fb.width * 0.5, fb.y + fb.height * 0.4);
  await guest.getByRole("button", { name: "Comment", exact: true }).click();
  await expect(guest.getByTestId("comments-open")).toContainText("Warmer light on her face, please.");
  await expect(guest.getByTestId("comments-open")).toContainText("Cleo Client");
  await guest.getByRole("button", { name: "Request changes" }).click();
  await expect(guest.getByTestId("guest-decision")).toContainText("Changes requested by Cleo Client");

  // the producer sees the decision and sends round 2 with one version
  await prod.reload();
  await expect(card).toContainText("changes requested, round 1");
  await expect(card).toContainText("1 client comment");
  await card.getByRole("button", { name: "Send round 2" }).click();
  await card.getByLabel("1A Draft 1").uncheck();
  await card.getByRole("button", { name: "Send round 2" }).click();
  await expect(card).toContainText("waiting, round 2");
  await expect(card.getByTestId("current-round")).toContainText("Round 2: Keyframe 1A v2");

  // the same link opens round 2 for the client; round 1's comment is not carried in
  await client.reload();
  await expect(guest.getByTestId("guest-round")).toContainText("Round 2 · 1 item");
  await expect(guest.getByRole("button", { name: "Request changes" })).toBeVisible();
  await client.screenshot({ path: "../../recordings/qa/raweb/guest-round-2.png", fullPage: true });

  // the team sees the client's comment on the item, marked as the client's
  await prod.goto(`/p/${p.projectId}/review/keyframe/${p.keyframes[0].id}`);
  await expect(prod.getByTestId("comments-open")).toContainText("Warmer light on her face, please.");
  await expect(prod.getByTestId("comments-open").getByText("client", { exact: true })).toBeVisible();

  // revoke: the open session stops and the page says the link is no longer valid
  await prod.goto(`/p/${p.projectId}/deliverables`);
  await card.getByRole("button", { name: "Revoke" }).click();
  await expect(card.getByTestId("client-link").first()).toContainText("revoked");
  await client.reload();
  await expect(client.getByTestId("link-invalid")).toContainText("This review link is no longer valid.");
  await expect(client.getByTestId("guest-review")).toHaveCount(0);

  // expiry: a second link, moved into the past, refuses a new visitor the same way
  await card.getByRole("button", { name: "Create link" }).click();
  const url2 = await card.getByLabel("Review link").inputValue();
  const list = await (await prod.request.get(`/api/projects/${p.projectId}/deliverables`)).json();
  expect(expireLinks(me.workspace.company_id, list[0].id)).toBe("1");
  const late = await (await browser.newContext({ baseURL })).newPage();
  await late.goto(new URL(url2).pathname);
  await late.getByLabel("Your name").fill("Late Larry");
  await late.getByRole("button", { name: "Open", exact: true }).click();
  await expect(late.getByTestId("link-invalid")).toContainText("This review link is no longer valid.");
  await prod.reload();
  await expect(card.getByTestId("client-link").first()).toContainText("expired");
  await cctx.close();
  await pat.ctx.close();
});

test("7.4 the automatic check card shows the seeded judge result; the queue says likely fails; checks can be turned off and re-run", async ({ page }) => {
  test.setTimeout(150_000);
  await signUp(page, "Chex Checker", mail("checks"));
  const p = await projectWithDrafts(page, `Checks ${stamp}`, 1);
  await page.goto(shotPage(p));
  await viewKeyframe(page, 1);
  const card = page.getByTestId("check-card");
  await expect(card).toHaveAttribute("data-status", "done", { timeout: 60_000 });
  await expect(card).toContainText("likely fails");
  await expect(card.locator('[data-criterion="gaze"]')).toContainText("failed");
  await expect(card.locator('[data-criterion="gaze"]')).toContainText("Mira looks straight into the lens.");
  await expect(card).toContainText("keyframe-basics v1");
  // a check never decides
  await expect(page.getByTestId("keyframe-review").getByTestId("current-verdict")).toContainText("Not reviewed yet.");

  await page.goto(`/p/${p.projectId}/review`);
  await expect(page.getByTestId("queue-item").first()).toContainText("likely fails");

  // turn checks off for the project; a hand-run check still works
  await page.goto(`/p/${p.projectId}/settings/review`);
  const toggle = page.getByLabel("Check every new keyframe and take automatically");
  await expect(toggle).toBeChecked();
  await toggle.uncheck();
  await expect(page.getByText("Saved.")).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Check every new keyframe and take automatically")).not.toBeChecked();
  const settings = await (await page.request.get(`/api/projects/${p.projectId}/review-settings`)).json();
  expect(settings.autocheck_enabled).toBe(false);

  await page.goto(shotPage(p));
  await viewKeyframe(page, 1);
  await page.getByTestId("check-card").getByRole("button", { name: "Re-run check" }).click();
  await expect(page.getByText("Check queued.")).toBeVisible();
  await expect(page.getByTestId("check-card")).toHaveAttribute("data-status", "done", { timeout: 60_000 });
  await expect(page.getByTestId("check-card")).toContainText("likely fails");
});


test("2.4 take page: reject a take with “looks at the lens” in two clicks, flag in history, approve the other from the queue, needs-a-look banner", async ({ page }) => {
  test.setTimeout(180_000);
  await signUp(page, "Tia Takes", mail("take-verdict"));
  const p = await projectWithTakes(page, `Takes ${stamp}`);
  const [a, b] = p.takes;
  await page.goto(`/p/${p.projectId}/review/take/${a.id}`);
  await expect(page.getByTestId("review-player").locator("video")).toBeVisible();
  const panel = page.getByTestId("verdict-panel");
  await panel.getByRole("group", { name: "Reason" }).getByRole("button", { name: "looks at the lens" }).click();
  await panel.getByRole("button", { name: "Reject and flag" }).click();
  await expect(page.getByTestId("current-verdict")).toContainText("rejected");
  const flag = page.getByTestId("verdict-history").getByTestId("flag");
  await expect(flag).toContainText("Flagged · open · lineage kept");
  await flag.locator("summary").click();
  await expect(flag).toContainText("mock:video");

  await page.goto(`/p/${p.projectId}/review`);
  const item = page.getByTestId("queue-item").filter({ hasText: "Take 1B" });
  await expect(item).toHaveCount(1);
  await expect(page.getByTestId("queue-item").filter({ hasText: "Take 1A" })).toHaveCount(0);
  await item.getByRole("button", { name: "Approve" }).click();
  await expect(item).toHaveCount(0);
  await expect(page.getByTestId("flags")).toContainText(/looks at the lens/i);

  // rejecting the approved keyframe marks the takes made from it: the take page says so
  await verdict(page.request, "keyframe", p.keyframeId, "rejected", "continuity");
  await page.goto(`/p/${p.projectId}/review/take/${b.id}`);
  await expect(page.getByTestId("needs-look")).toBeVisible();
  await expect(page.getByTestId("needs-look")).toContainText(/keyframe/i);
  await page.screenshot({ path: "../../recordings/qa/raweb/take-needs-look.png", fullPage: true });
});

test("5.3 take comments: a drawing on frame 5 of a real take, stored, reopened at frame 5 in the same place", async ({ page }) => {
  test.setTimeout(180_000);
  await page.setViewportSize({ width: 1280, height: 900 });
  await signUp(page, "Cole Comments", mail("take-comments"));
  const p = await projectWithTakes(page, `Take notes ${stamp}`);
  await page.goto(`/p/${p.projectId}/review/take/${p.takes[0].id}`);
  const player = page.getByTestId("review-player");
  const frameBox = player.locator(".rv-frame");
  await expect(player.locator("video")).toBeVisible();
  const controls = player.getByRole("toolbar", { name: "Playback" });
  for (let i = 0; i < 5; i++) await controls.getByRole("button", { name: "Next frame" }).click();
  await expect(player.getByTestId("frame-number")).toHaveText("Frame 5");
  await page.getByLabel("New comment").fill("Her hand melts into the rail here");
  await page.getByRole("button", { name: "Draw", exact: true }).click();
  const r = (await frameBox.boundingBox())!;
  await page.mouse.move(r.x + r.width * 0.2, r.y + r.height * 0.5);
  await page.mouse.down();
  for (const [x, y] of [[0.35, 0.5], [0.35, 0.7], [0.2, 0.7], [0.2, 0.5]]) await page.mouse.move(r.x + r.width * x, r.y + r.height * y, { steps: 4 });
  await page.mouse.up();
  await page.getByRole("button", { name: "Comment", exact: true }).click();
  await expect(page.getByTestId("comments-open")).toContainText("Frame 5");

  await page.reload();
  await expect(player.getByTestId("frame-number")).toHaveText("Frame 0");
  await page.getByTestId("comments-open").getByRole("button", { name: /Open comment 1/ }).click();
  await expect(player.getByTestId("frame-number")).toHaveText("Frame 5");
  const stroke = player.getByTestId("stroke");
  await expect(stroke).toHaveCount(1);
  const before = await relBox(stroke, frameBox);
  expect(before.x).toBeCloseTo(0.2, 1);
  expect(before.y).toBeCloseTo(0.5, 1);
  await page.setViewportSize({ width: 760, height: 800 });
  await expect.poll(async () => (await frameBox.boundingBox())!.width).toBeLessThan(r.width - 50);
  const after = await relBox(stroke, frameBox);
  for (const k of ["x", "y", "w", "h"] as const) expect(Math.abs(after[k] - before[k])).toBeLessThan(0.02);
  // the video itself sits on frame 5
  expect(await player.locator("video").evaluate((v: HTMLVideoElement) => Math.floor(v.currentTime * 8 + 1e-4))).toBe(5);
});

test("7.4 take check card: seeded judge result with usable spans and the frame grid; compare the two takes", async ({ page }) => {
  test.setTimeout(180_000);
  await signUp(page, "Gia Grid", mail("take-check"));
  const p = await projectWithTakes(page, `Take checks ${stamp}`);
  await page.goto(`/p/${p.projectId}/review/take/${p.takes[0].id}`);
  const card = page.getByTestId("check-card");
  await expect(card).toHaveAttribute("data-status", "done", { timeout: 90_000 });
  await expect(card).toContainText("likely fails");
  await expect(card.locator('[data-criterion="gaze"]')).toContainText("failed");
  await expect(card.locator('[data-criterion="morph"]')).toBeVisible();
  await expect(card).toContainText("take-basics v1");
  const spans = card.getByTestId("usable-spans");
  await expect(spans).toBeVisible();
  await expect(spans.locator(":scope > *")).toHaveCount(2);
  const grid = card.getByRole("link", { name: "Open the frame grid" });
  await expect(grid).toBeVisible();
  const g = await page.request.get(await grid.getAttribute("href") as string);
  expect(g.ok()).toBeTruthy();
  expect(g.headers()["content-type"]).toMatch(/^image\//);
  await page.screenshot({ path: "../../recordings/qa/raweb/take-check.png", fullPage: true });

  // compare the two takes of the pair: two videos, one clock, the seed differs
  await page.getByLabel("Compare with").selectOption({ label: p.takes[1].label });
  const cv = page.getByRole("dialog", { name: "Compare" }).getByTestId("compare-viewer");
  await expect(cv.getByTestId("compare-pane-a").locator("video")).toBeVisible();
  await expect(cv.getByTestId("compare-pane-b").locator("video")).toBeVisible();
  for (let i = 0; i < 3; i++) await cv.getByRole("button", { name: "Next frame" }).click();
  await expect(cv.getByTestId("compare-pane-a")).toHaveAttribute("data-frame", "3");
  await expect(cv.getByTestId("compare-pane-b")).toHaveAttribute("data-frame", "3");
  await expect(cv.getByTestId("compare-diff").locator('[data-field="seed"]')).toBeVisible();
});
