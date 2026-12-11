// SPDX-License-Identifier: AGPL-3.0-or-later
import { execFileSync } from "node:child_process";
import path from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { csrf, newProject, signUp } from "./gen-helpers";
import { addToProject, join } from "./review-helpers";

// edit-and-delivery web: the Edit tab (6.1-6.3), the Delivery tab (7.7). The cut is seeded with ffmpeg-made
// takes (e2e/fixtures/edit_demo.py, the API's own edit fixtures): six approved shots of "The Count", two voice
// lines and a music bed. Renders run on the worker's render pool (ffmpeg); no model or paid provider is used.

const API_DIR = process.env.E2E_API_DIR || path.resolve(__dirname, "../../api");
const SHOTS = ["10A", "11B", "12B", "12C", "13A", "13E"];

const stamp = Date.now();
const mail = (who: string) => `${who}-${stamp}@example.com`;

/** A project with the seeded cut's shots and approved takes; returns {projectId, takes: code -> take id}. */
async function seededProject(page: Page, title: string) {
  const projectId = await newProject(page, title);
  const me = await (await page.request.get("/api/auth/me")).json();
  const companyId = me.orgs.find((o: { active: boolean }) => o.active).company_id;
  const out = execFileSync("uv", ["run", "--quiet", "python", path.resolve(__dirname, "fixtures/edit_demo.py"), companyId, projectId, me.user.id], {
    cwd: API_DIR,
    encoding: "utf8",
  });
  const seed = JSON.parse(out.trim().split("\n").pop()!) as { takes: Record<string, string>; voice: { clip_id: string; asset_id: string; frames: number; text: string }[] };
  return { projectId, ...seed };
}

const v1Order = (page: Page) =>
  page
    .locator('[data-track="V1"] [data-clip]')
    .evaluateAll((els) => els.map((e) => ({ id: e.getAttribute("data-clip")!, at: Number(e.getAttribute("data-at")) })).sort((a, b) => a.at - b.at).map((c) => c.id));

const version = async (page: Page) => Number((await page.getByTestId("running-length").textContent())!.match(/version (\d+)/)![1]);

test("6.1-6.3 the editor assembles, inspects, reorders, undoes, trims, splits and plays the cut", async ({ page, browser, baseURL }) => {
  test.setTimeout(240_000);
  await signUp(page, "Eda Editor", mail("owner"));
  const { projectId } = await seededProject(page, `The Count ${stamp}`);

  // 6.1 the Edit tab from the project rail; an empty cut offers Assemble
  await page.goto(`/p/${projectId}`);
  await page.getByRole("navigation", { name: "Project" }).getByRole("link", { name: "Edit", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Edit", exact: true })).toBeVisible();
  await expect(page.getByText("Nothing on the timeline yet.")).toBeVisible();
  await page.getByRole("button", { name: "Assemble" }).click();
  await expect(page.getByText(/Added 10A, 11B, 12B, 12C, 13A, 13E/)).toBeVisible();
  expect(await v1Order(page)).toEqual(SHOTS);
  await expect(page.locator('[data-track="A2"] [data-clip]')).toHaveCount(1); // the music bed
  await expect(page.getByTestId("running-length")).toContainText("Running length 20.3s (00:00:20:07) · version 1");

  // selecting 13A shows its source take and in/out
  await page.locator('[data-clip="13A"]').click();
  const insp = page.getByTestId("inspector");
  await expect(insp).toContainText("Clip 13A");
  await expect(page.getByTestId("inspector-source")).toContainText("Take 1A");
  await expect(page.getByTestId("inspector-source").getByRole("link")).toHaveAttribute("href", /\/shots\/[0-9a-f-]+\/takes$/);
  await expect(page.getByTestId("inspector-inout")).toContainText("00:00:00:00 – 00:00:03:10 (0–82)");
  await expect(page.getByTestId("timecode")).toHaveText("13A · 00:00:11:21");
  await page.screenshot({ path: "../../recordings/lsweb-playwright/edit-13A.png", fullPage: true });

  // 6.2 drag 13A before 12B: a new version; undo saves the previous order as a newer version
  await page.locator('[data-clip="13A"]').dragTo(page.locator('[data-clip="12B"]'));
  await expect.poll(() => v1Order(page)).toEqual(["10A", "11B", "13A", "12B", "12C", "13E"]);
  expect(await version(page)).toBe(2);
  await page.getByRole("button", { name: "Undo" }).click();
  await expect.poll(() => v1Order(page)).toEqual(SHOTS);
  await expect(page.getByText("Version 1 restored as version 3.")).toBeVisible();
  expect(await version(page)).toBe(3);
  await page.getByRole("button", { name: "Redo" }).click();
  await expect.poll(() => v1Order(page)).toEqual(["10A", "11B", "13A", "12B", "12C", "13E"]);
  expect(await version(page)).toBe(4);
  await page.keyboard.press("Control+z"); // the keyboard undo, back to shot order
  await expect.poll(() => v1Order(page)).toEqual(SHOTS);
  expect(await version(page)).toBe(5);

  // trim the tail of 13A by dragging its handle 12 frames left (2 px a frame); later clips ripple up
  await page.locator('[data-clip="13A"]').click();
  const handle = page.getByLabel("Trim the tail of 13A");
  const box = (await handle.boundingBox())!;
  await page.mouse.move(box.x + 3, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + 3 - 24, box.y + box.height / 2, { steps: 4 });
  await page.mouse.up();
  await expect(page.getByTestId("inspector-inout")).toContainText("(0–70)");
  await expect(page.locator('[data-clip="13E"]')).toHaveAttribute("data-at", "355"); // 367, rippled up by the 12 trimmed frames
  // split 11B at the playhead (S), then delete the second part with ripple
  await page.locator('[data-clip="11B"]').click();
  for (let i = 0; i < 24; i++) await page.keyboard.press("ArrowRight");
  await page.keyboard.press("s");
  await expect(page.locator('[data-track="V1"] [data-clip]')).toHaveCount(7);
  const parts = await v1Order(page);
  const second = parts[2];
  expect(second).toMatch(/^11B/);
  await page.locator(`[data-clip="${second}"]`).click();
  await page.keyboard.press("Delete");
  await expect(page.locator('[data-track="V1"] [data-clip]')).toHaveCount(6);
  await expect(page.locator('[data-clip="12B"]')).toHaveAttribute("data-at", String(77 + 24));

  // the versions drawer lists every save; restore the assembly
  await page.getByRole("button", { name: "Versions" }).click();
  const drawer = page.getByTestId("versions");
  await expect(drawer.locator("li[data-version]")).toHaveCount(8);
  await drawer.getByRole("button", { name: "Restore v1" }).click();
  await expect.poll(() => v1Order(page)).toEqual(SHOTS);
  await expect(page.getByTestId("running-length")).toContainText("20.3s");

  // 6.3 play across the clips: at each cut the incoming picture is within one frame of the audio clock
  await page.locator(".lanes").click({ position: { x: 2, y: 70 } }); // playhead to the start
  await page.getByRole("button", { name: "Play or pause" }).click();
  await expect(page.getByTestId("viewer")).toHaveAttribute("data-playing", "true");
  const log = page.getByTestId("boundary-log").locator("li");
  await expect(log).toHaveCount(5, { timeout: 40_000 });
  const cuts = await log.evaluateAll((els) => els.map((e) => ({ clip: e.getAttribute("data-clip"), at: Number(e.getAttribute("data-at")), picture: Number(e.getAttribute("data-picture")), clock: Number(e.getAttribute("data-clock")) })));
  expect(cuts.map((c) => c.clip)).toEqual(SHOTS.slice(1));
  for (const c of cuts) {
    expect(Math.abs(c.picture - c.clock), JSON.stringify(c)).toBeLessThanOrEqual(1);
    expect(c.picture - c.at, JSON.stringify(c)).toBeGreaterThanOrEqual(0);
    expect(c.picture - c.at, JSON.stringify(c)).toBeLessThanOrEqual(3);
  }
  await expect(page.getByTestId("viewer")).toHaveAttribute("data-playing", "false", { timeout: 15_000 });

  // a reviewer on the team sees the cut read-only
  const rev = await join(page, browser, baseURL, "reviewer", "Rae Reviewer", mail("reviewer"));
  await addToProject(page, projectId, rev.userId, "reviewer");
  await rev.page.goto(`/p/${projectId}/edit`);
  await expect.poll(() => v1Order(rev.page)).toEqual(SHOTS);
  await rev.page.locator('[data-clip="12C"]').click();
  await expect(rev.page.getByTestId("inspector-source")).toContainText("Take 1A");
  for (const name of ["Assemble", "Split", "Undo", "Render preview", "Render master", "Save clip"]) await expect(rev.page.getByRole("button", { name, exact: true })).toHaveCount(0);
  await expect(rev.page.getByLabel("Trim the tail of 12C")).toHaveCount(0);
  await rev.ctx.close();

  // a client guest with one shared shot sees only that clip; no needs-a-look or notes
  const cli = await join(page, browser, baseURL, "client", "Cleo Client", mail("client"));
  await addToProject(page, projectId, cli.userId, "client");
  const tl = await (await page.request.get(`/api/projects/${projectId}/timeline`)).json();
  const shot12C = tl.doc.tracks[0].clips.find((c: { id: string }) => c.id === "12C").shot_id;
  const sh = await page.request.post(`/api/projects/${projectId}/shares`, { headers: await csrf(page.request), data: { user_id: cli.userId, items: [{ item_type: "shot", item_id: shot12C }] } });
  expect(sh.ok(), await sh.text()).toBeTruthy();
  await cli.page.goto(`/p/${projectId}/edit`);
  await expect.poll(() => v1Order(cli.page)).toEqual(["12C"]);
  await expect(cli.page.locator('[data-track="A2"] [data-clip]')).toHaveCount(1); // the music keeps its place, nothing more
  await expect(cli.page.getByRole("button", { name: "Assemble" })).toHaveCount(0);
  const guestTl = await (await cli.page.request.get(`/api/projects/${projectId}/timeline`)).json();
  for (const s of SHOTS.filter((x) => x !== "12C")) expect(JSON.stringify(guestTl.doc)).not.toContain(`"${s}"`);
  expect(guestTl.doc.tracks.find((t: { id: string }) => t.id === "A2").clips[0].source).toEqual({ type: "audio_clip" });
  expect(guestTl.needs_look).toEqual({});
  await cli.ctx.close();

  // signed out: sent to sign in; the API answers 401
  const anon = await browser.newContext({ baseURL });
  const ap = await anon.newPage();
  await ap.goto(`/p/${projectId}/edit`);
  await expect(ap).toHaveURL(/\/signin/);
  expect((await ap.request.get(`/api/projects/${projectId}/timeline`)).status()).toBe(401);
  await anon.close();
});

test("7.7 the producer delivers the cut to YouTube and vertical, ticks the manual items and marks it delivered", async ({ page, browser, baseURL }) => {
  test.setTimeout(300_000);
  await signUp(page, "Paz Producer", mail("deliver"));
  const { projectId, voice } = await seededProject(page, `The Count delivery ${stamp}`);
  const h = await csrf(page.request);
  // the cut: assembled, with both voice lines on A1 (so there are captions)
  const asm = await page.request.post(`/api/projects/${projectId}/timeline/assemble`, { headers: h, data: {} });
  expect(asm.ok(), await asm.text()).toBeTruthy();
  const tl = (await asm.json()).timeline;
  const ops = voice.map((v, i) => ({ op: "insert", track: "A1", source: { type: "audio_clip", clip_id: v.clip_id, asset_id: v.asset_id }, src_in: 0, src_out: v.frames, at: i === 0 ? 24 : 24 + v.frames + 120, text: v.text }));
  const ed = await page.request.post(`/api/timelines/${tl.id}/edits`, { headers: h, data: { base_version: 1, ops, note: "Voice lines", via: "editor" } });
  expect(ed.ok(), await ed.text()).toBeTruthy();

  await page.goto(`/p/${projectId}`);
  await page.getByRole("navigation", { name: "Project" }).getByRole("link", { name: "Delivery", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Delivery", exact: true })).toBeVisible();
  const form = page.getByTestId("new-delivery");
  await expect(form.getByLabel("Version of the cut")).toHaveValue("2"); // defaults to the latest
  await form.locator('[data-preset="youtube_1080"]').getByRole("checkbox").check();
  await form.locator('[data-preset="vertical_1080x1920"]').getByRole("checkbox").check();
  await expect(form.locator('[data-preset="vertical_1080x1920"] select')).toHaveValue("crop");
  await form.locator('[data-preset="vertical_1080x1920"] input[type="range"]').fill("0.4");
  await expect(form.locator('[data-preset="youtube_1080"] select')).toHaveCount(0); // 16:9 needs no reframe
  await form.getByRole("button", { name: "Render" }).click();
  await expect(page.getByText("Rendering 2 outputs from version 2.")).toBeVisible();

  const d = page.getByTestId("delivery");
  await expect(d).toHaveAttribute("data-state", "ready", { timeout: 240_000 });
  const yt = d.locator('[data-output="youtube_1080"]');
  const vert = d.locator('[data-output="vertical_1080x1920"]');
  await expect(yt).toContainText("1920×1080");
  await expect(vert).toContainText("1080×1920");
  await expect(vert).toContainText("crop at 40%");
  for (const row of [yt, vert]) {
    await expect(row).toContainText(/-1[0-9]\.\d LUFS · -\d\.\d dBTP/);
    await expect(row.getByRole("link", { name: "Download" })).toHaveAttribute("href", /\/api\/media\//);
  }
  const href = (await yt.getByRole("link", { name: "Download" }).getAttribute("href"))!;
  const file = await page.request.get(href);
  expect(file.ok()).toBeTruthy();
  expect((await file.body()).length).toBeGreaterThan(10_000);
  await expect(d.getByRole("button", { name: "Send for client review" })).toHaveCount(0); // a solo workspace

  // checklist: automatic results, manual ticks; captions from the voice lines
  const checks = page.getByTestId("checklist");
  await expect(checks.locator('[data-check="loudness_ok"]')).toHaveAttribute("data-state", "pass");
  await expect(checks.locator('[data-check="no_needs_a_look"]')).toHaveAttribute("data-state", "pass");
  await expect(checks.locator('[data-check="client_approved"]')).toHaveCount(0); // team only
  const caps = page.getByTestId("captions");
  await expect(caps.getByLabel("Caption 1")).toHaveValue(voice[0].text);
  await expect(caps.getByLabel("Caption 2")).toHaveValue(voice[1].text);
  await caps.getByLabel("Caption 2").fill("Nobody comes up short. Not on my shift.");
  await page.getByRole("button", { name: "Save captions" }).click();
  await expect(page.getByText("Captions saved.")).toBeVisible();
  const srtHref = (await page.getByRole("link", { name: "SRT" }).getAttribute("href"))!;
  const srtText = await (await page.request.get(srtHref)).text();
  expect(srtText).toContain("00:00:01,000 -->");
  expect(srtText).toContain("Nobody comes up short. Not on my shift.");

  // Mark delivered with manual items open asks for a reason; tick them instead
  const open = await checks.locator('li[data-state="open"], li[data-state="fail"]').count();
  if (open) {
    await page.getByRole("button", { name: "Mark delivered" }).click();
    const dlg = page.getByRole("dialog", { name: "Deliver with items open?" });
    await expect(dlg).toBeVisible();
    await dlg.getByRole("button", { name: "Cancel" }).click();
  }
  for (const key of ["music_rights_cleared", "credits_checked"]) {
    await checks.locator(`[data-check="${key}"]`).getByRole("checkbox").check();
    await expect(checks.locator(`[data-check="${key}"]`)).toHaveAttribute("data-state", "ticked");
  }
  await page.screenshot({ path: "../../recordings/lsweb-playwright/delivery-ready.png", fullPage: true });
  await page.getByRole("button", { name: "Mark delivered" }).click();
  await expect(d).toHaveAttribute("data-state", "done");
  await expect(page.getByTestId("delivered")).toContainText("Delivered");

  // OTIO export of the delivered version
  await page.getByRole("button", { name: "Export OTIO" }).click();
  await expect(page.getByTestId("otio-file")).toBeVisible({ timeout: 60_000 });

  // a newer cut leaves the delivery on version 2 and says so
  const ed2 = await page.request.post(`/api/timelines/${tl.id}/edits`, { headers: h, data: { base_version: 2, ops: [{ op: "trim", clip: "13E", src_out: 100 }], note: "Tighter end", via: "editor" } });
  expect(ed2.ok(), await ed2.text()).toBeTruthy();
  await page.reload();
  await expect(page.getByTestId("newer-cut")).toContainText("A newer cut exists (version 3). This delivery stays on version 2.");

  // an editor manages delivery; a reviewer sees it read-only; a client guest gets nothing; signed out -> sign in
  const rev = await join(page, browser, baseURL, "reviewer", "Rex Reviewer", mail("rev2"));
  await addToProject(page, projectId, rev.userId, "reviewer");
  await rev.page.goto(`/p/${projectId}/delivery`);
  await expect(rev.page.getByTestId("delivery")).toHaveAttribute("data-state", "done");
  await expect(rev.page.getByTestId("new-delivery")).toHaveCount(0);
  await expect(rev.page.getByRole("button", { name: "Export OTIO" })).toHaveCount(0);
  await expect(rev.page.getByTestId("checklist").getByRole("checkbox").first()).toBeDisabled();
  await rev.ctx.close();
  const cli = await join(page, browser, baseURL, "client", "Cora Client", mail("cli2"));
  await addToProject(page, projectId, cli.userId, "client");
  await cli.page.goto(`/p/${projectId}/delivery`);
  await expect(cli.page.getByTestId("delivery-hidden")).toBeVisible();
  expect((await cli.page.request.get(`/api/projects/${projectId}/deliveries`)).status()).toBe(404);
  await cli.ctx.close();
  const anon = await browser.newContext({ baseURL });
  const ap = await anon.newPage();
  await ap.goto(`/p/${projectId}/delivery`);
  await expect(ap).toHaveURL(/\/signin/);
  expect((await ap.request.get(`/api/projects/${projectId}/deliveries`)).status()).toBe(401);
  await anon.close();
});

test("9.1 end to end on the seeded demo: assemble, trim, render the master, deliver two presets, export OTIO", async ({ page }) => {
  test.setTimeout(420_000);
  await signUp(page, "Eli Endtoend", mail("e2e"));
  const { projectId } = await seededProject(page, `The Count end to end ${stamp}`);

  // assemble the approved takes in script order
  await page.goto(`/p/${projectId}`);
  await page.getByRole("navigation", { name: "Project" }).getByRole("link", { name: "Edit", exact: true }).click();
  await page.getByRole("button", { name: "Assemble" }).click();
  await expect(page.getByText(/Added 10A, 11B, 12B, 12C, 13A, 13E/)).toBeVisible();
  expect(await v1Order(page)).toEqual(SHOTS);
  await expect(page.getByTestId("running-length")).toContainText("Running length 20.3s (00:00:20:07) · version 1");

  // trim the tail of 13A by 12 frames: version 2, the picture 12 frames shorter
  await page.locator('[data-clip="13A"]').click();
  const handle = page.getByLabel("Trim the tail of 13A");
  const box = (await handle.boundingBox())!;
  await page.mouse.move(box.x + 3, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + 3 - 24, box.y + box.height / 2, { steps: 4 });
  await page.mouse.up();
  await expect(page.getByTestId("inspector-inout")).toContainText("(0–70)");
  await expect(page.locator('[data-clip="13E"]')).toHaveAttribute("data-at", "355"); // rippled up 12 frames
  await expect(page.getByTestId("running-length")).toContainText("version 2 · Trimmed the tail of 13A"); // the music bed keeps the length

  // render the master of version 2 from the originals
  await page.getByRole("button", { name: "Render master" }).click();
  await expect(page.getByText("Master rendered.")).toBeVisible({ timeout: 240_000 });
  const master = page.getByTestId("master-render");
  await expect(master).toContainText("Master of version 2");
  await expect(master).toContainText(/-?\d+\.\d LUFS/);
  const masterFile = await page.request.get((await master.getByRole("link", { name: "download" }).getAttribute("href"))!);
  expect(masterFile.ok()).toBeTruthy();
  expect((await masterFile.body()).length).toBeGreaterThan(10_000);
  await page.screenshot({ path: "../../recordings/lsweb-playwright/e2e-master.png", fullPage: true });

  // deliver version 2 to YouTube and vertical
  await page.getByRole("navigation", { name: "Project" }).getByRole("link", { name: "Delivery", exact: true }).click();
  const form = page.getByTestId("new-delivery");
  await expect(form.getByLabel("Version of the cut")).toHaveValue("2");
  await form.locator('[data-preset="youtube_1080"]').getByRole("checkbox").check();
  await form.locator('[data-preset="vertical_1080x1920"]').getByRole("checkbox").check();
  await form.getByRole("button", { name: "Render" }).click();
  await expect(page.getByText("Rendering 2 outputs from version 2.")).toBeVisible();
  const d = page.getByTestId("delivery");
  await expect(d).toHaveAttribute("data-state", "ready", { timeout: 300_000 });
  for (const [key, size] of [["youtube_1080", "1920×1080"], ["vertical_1080x1920", "1080×1920"]]) {
    const row = d.locator(`[data-output="${key}"]`);
    await expect(row).toContainText(size);
    await expect(row).toContainText(/-1[0-9]\.\d LUFS · -\d+\.\d dBTP/); // music only: the peak sits lower than with the voice lines
    const file = await page.request.get((await row.getByRole("link", { name: "Download" }).getAttribute("href"))!);
    expect(file.ok()).toBeTruthy();
    expect((await file.body()).length).toBeGreaterThan(10_000);
  }

  // export OTIO for another editor: the six clips of version 2, 13A ending at the trimmed frame
  await page.getByRole("button", { name: "Export OTIO" }).click();
  const otioLink = page.getByTestId("otio-file");
  await expect(otioLink).toBeVisible({ timeout: 60_000 });
  const otio = JSON.parse(await (await page.request.get((await otioLink.getAttribute("href"))!)).text());
  expect(otio.OTIO_SCHEMA).toMatch(/^Timeline\./);
  const video = otio.tracks.children.find((t: { kind: string }) => t.kind === "Video");
  const clips = video.children.filter((c: { OTIO_SCHEMA: string }) => c.OTIO_SCHEMA.startsWith("Clip"));
  expect(clips.map((c: { name: string }) => c.name)).toEqual(SHOTS);
  expect(clips.find((c: { name: string }) => c.name === "13A").source_range.duration.value).toBe(70);
  await page.screenshot({ path: "../../recordings/lsweb-playwright/e2e-delivered.png", fullPage: true });
});

test("8.3 the editor upscales 12B with the mock upscaler and switches the clip between original and upscaled", async ({ page, browser, baseURL }) => {
  test.setTimeout(240_000);
  await signUp(page, "Uma Editor", mail("upscale"));
  const { projectId, takes } = await seededProject(page, `The Count upscale ${stamp}`);
  const h = await csrf(page.request);
  const asm = await page.request.post(`/api/projects/${projectId}/timeline/assemble`, { headers: h, data: {} });
  expect(asm.ok(), await asm.text()).toBeTruthy();
  const tid = (await asm.json()).timeline.id;

  await page.goto(`/p/${projectId}/edit`);
  await page.locator('[data-track="V1"] [data-clip="12B"]').click();
  await page.getByRole("button", { name: "Upscale…" }).click();
  const dlg = page.getByTestId("upscale-dialog");
  await expect(dlg.getByTestId("upscale-clips").getByRole("checkbox", { name: "12B" })).toBeChecked(); // the selected clip
  await expect(dlg.getByTestId("upscale-clips").getByRole("checkbox", { name: "13A" })).not.toBeChecked();
  await dlg.getByLabel("Factor").selectOption("2");
  await dlg.getByLabel("Upscaler").selectOption("mock:video-upscale");
  await dlg.getByRole("button", { name: "Get a quote" }).click();
  // the quote: local GPU time, no cost; nothing runs before the yes, which waits for the graded input
  await expect(dlg.getByTestId("upscale-total")).toHaveText("free");
  await expect(dlg.getByTestId("upscale-gpu")).toContainText(/GPU time \d+ (s|min)/);
  await expect(dlg.locator('[data-clip="12B"]')).toHaveAttribute("data-ready", "yes", { timeout: 60_000 });
  await page.screenshot({ path: "../../recordings/lsweb-playwright/upscale-quote.png" });
  await dlg.getByRole("button", { name: "Upscale", exact: true }).click();
  await expect(page.getByText("Upscaling 1 clip.")).toBeVisible();

  // done: the inspector offers the switch; the cut still plays the original
  const sw = page.getByTestId("inspector-upscale");
  await expect(sw).toContainText("ready", { timeout: 90_000 });
  await expect(sw).toHaveAttribute("data-using", "original");
  const v0 = await version(page);
  await sw.getByRole("button", { name: "Upscaled" }).click();
  await expect(page.getByText("12B now plays the upscaled take.")).toBeVisible();
  await expect(sw).toHaveAttribute("data-using", "upscaled");
  expect(await version(page)).toBe(v0 + 1);
  const ups = await (await page.request.get(`/api/timelines/${tid}/upscales`)).json();
  const doc = (await (await page.request.get(`/api/projects/${projectId}/timeline`)).json()).doc;
  const clip = doc.tracks.flatMap((t: { clips: { id: string }[] }) => t.clips).find((c: { id: string }) => c.id === "12B");
  expect(clip.source.take_id).toBe(ups[0].result_take_id);
  expect(clip.source.take_id).not.toBe(takes["12B"]);
  await page.screenshot({ path: "../../recordings/lsweb-playwright/upscale-switch.png", fullPage: true });
  await sw.getByRole("button", { name: "Original" }).click();
  await expect(sw).toHaveAttribute("data-using", "original");
  expect(await version(page)).toBe(v0 + 2);

  // a reviewer sees no Upscale button and no switch
  const rev = await join(page, browser, baseURL, "reviewer", "Remi Reviewer", mail("upreviewer"));
  await addToProject(page, projectId, rev.userId, "reviewer");
  await rev.page.goto(`/p/${projectId}/edit`);
  await rev.page.locator('[data-track="V1"] [data-clip="12B"]').click();
  await expect(rev.page.getByTestId("inspector-upscale")).toBeVisible();
  await expect(rev.page.getByTestId("inspector-upscale").getByRole("button", { name: "Upscaled" })).toBeDisabled();
  await expect(rev.page.getByRole("button", { name: "Upscale…" })).toHaveCount(0);
  expect((await rev.page.request.post(`/api/timelines/${tid}/upscale/quote`, { headers: await csrf(rev.page.request), data: { clips: ["12B"], factor: 2, model_id: "mock:video-upscale" } })).status()).toBe(403);
  await rev.ctx.close();

  // a client guest with 12B shared: no upscales listed, no Upscale button
  const cli = await join(page, browser, baseURL, "client", "Cora Client", mail("upclient"));
  await addToProject(page, projectId, cli.userId, "client");
  expect((await (await cli.page.request.get(`/api/timelines/${tid}/upscales`)).json())).toEqual([]);
  await cli.page.goto(`/p/${projectId}/edit`);
  await expect(cli.page.getByRole("button", { name: "Upscale…" })).toHaveCount(0);
  await cli.ctx.close();

  // signed out: 401
  const anon = await browser.newContext({ baseURL });
  expect((await anon.request.get(`/api/timelines/${tid}/upscales`)).status()).toBe(401);
  await anon.close();
});
