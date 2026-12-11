// SPDX-License-Identifier: AGPL-3.0-or-later
import { execFileSync } from "node:child_process";
import { copyFileSync } from "node:fs";
import path from "node:path";
import { expect, type APIRequestContext, type Browser, type Page } from "@playwright/test";
import { csrf, makeShot, newProject, openGateD, password, setModel, startDrafts } from "./gen-helpers";

// Shared setup for the review-and-approval e2e specs. Needs the API behind /api, and a worker serving the
// llm, gen and render pools with the fake model adapter reading its canned replies from a runtime file:
//   worker:  STUDIO_LLM_ADAPTER=fake STUDIO_FAKE_REPLIES=<repo>/recordings/raweb-fake-replies.json
//   tests:   E2E_FAKE_REPLIES=<the same path>
// The judge's answer must match the rubric of what it checks (keyframe-basics or take-basics), and the
// fake adapter keys replies by feature only, so each test copies in the reply it needs (`judgeReplies`).
// Tests run one at a time (workers: 1). Only mock providers make pictures and clips; no paid provider
// and no language model is called.

export const stamp = `${Date.now()}-${Math.floor(Math.random() * 1e6)}`;
export const mail = (who: string) => `raweb-${who}-${stamp}@studio.test`;
const API_DIR = process.env.E2E_API_DIR || path.resolve(__dirname, "../../api");

/** Point the fake judge at the canned answer for a keyframe or a take check. */
export function judgeReplies(kind: "keyframe" | "take") {
  const to = process.env.E2E_FAKE_REPLIES;
  if (!to) throw new Error("E2E_FAKE_REPLIES is not set: see the top of review-helpers.ts");
  copyFileSync(path.resolve(__dirname, "fixtures", kind === "take" ? "review-replies-take.json" : "review-replies.json"), to);
}

/** Wait until the automatic check of an output has finished (done or failed). */
export async function checkSettled(req: APIRequestContext, kind: string, id: string) {
  await expect
    .poll(async () => {
      const r = await req.get(`/api/review/${kind}/${id}/autocheck`);
      return r.ok() ? (await r.json()).status : "none";
    }, { timeout: 90_000 })
    .toMatch(/^(done|failed)$/);
}

export interface Shot {
  projectId: string;
  shotId: string;
  keyframes: { id: string; n: number; seed?: number | null }[];
}

/** A project with one shot and `n` free mock drafts, waited on until they are ready. */
export async function projectWithDrafts(page: Page, title: string, n = 2, code = "1A"): Promise<Shot> {
  const projectId = await newProject(page, title);
  const req = page.request;
  await openGateD(req, projectId);
  const shotId = await makeShot(req, projectId, code);
  await setModel(req, projectId, "keyframe_draft", "mock:image");
  await startDrafts(req, shotId, n);
  const keyframes = await readyKeyframes(req, shotId, n);
  return { projectId, shotId, keyframes };
}

/** Wait for `n` ready keyframes by polling the list the shot workspace polls (the user's own path). */
export async function readyKeyframes(req: APIRequestContext, shotId: string, n: number) {
  let ks: { id: string; n: number; state: string; seed?: number | null }[] = [];
  await expect
    .poll(
      async () => {
        ks = await (await req.get(`/api/shots/${shotId}/keyframes`)).json();
        return ks.filter((k) => k.state === "ready").length;
      },
      { timeout: 60_000 },
    )
    .toBeGreaterThanOrEqual(n);
  return ks.filter((k) => k.state === "ready").sort((a, b) => a.n - b.n);
}

/** A second person joins the owner's workspace through a link invitation, all through the API. */
export async function join(owner: Page, browser: Browser, baseURL: string | undefined, role: string, name: string, email: string) {
  const r = await owner.request.post("/api/invitations", { headers: await csrf(owner.request), data: { kind: "link", role } });
  expect(r.ok(), await r.text()).toBeTruthy();
  const link: string = (await r.json()).link;
  const token = new URL(link, "http://x").pathname.split("/").pop()!;
  const ctx = await browser.newContext({ baseURL });
  const page = await ctx.newPage();
  const s = await page.request.post("/api/auth/signup", { data: { email, name, password } });
  expect(s.ok(), await s.text()).toBeTruthy();
  const a = await page.request.post(`/api/invitations/by-token/${token}/accept`, { headers: await csrf(page.request) });
  expect(a.ok(), await a.text()).toBeTruthy();
  const me = await (await page.request.get("/api/auth/me")).json();
  return { ctx, page, userId: me.user.id as string };
}

/** Add a workspace member to a project with a role (the owner's request). */
export async function addToProject(owner: Page, projectId: string, userId: string, role: string) {
  const r = await owner.request.post(`/api/projects/${projectId}/members`, { headers: await csrf(owner.request), data: { user_id: userId, role } });
  expect(r.ok() || r.status() === 409, await r.text()).toBeTruthy();
}

/** Run a short Python snippet against the API's database (seeding what the UI cannot make). */
export function py(code: string): string {
  return execFileSync("uv", ["run", "--quiet", "python", "-c", code], { cwd: API_DIR, encoding: "utf8" }).trim();
}

/** Move every link of a deliverable into the past: links can only be made at least a day ahead. */
export function expireLinks(companyId: string, deliverableId: string): string {
  return py(`
from sqlalchemy import text
from studio.db import owner_session
with owner_session() as s:
    s.execute(text("select set_config('app.company_id', :c, true)"), {"c": "${companyId}"})
    n = s.execute(text("update client_links set expires_at = now() - interval '1 minute' where deliverable_id = :d and revoked_at is null"), {"d": "${deliverableId}"}).rowcount
    s.commit()
    print(n)
`)
    .split("\n")
    .pop()!;
}

export interface TakeRow {
  id: string;
  label: string;
  state: string;
  slot: string | null;
  fps: number | null;
  duration_s: number | null;
}

/** Choose a shot's keyframe (the one Animate uses). */
export async function chooseKeyframe(req: APIRequestContext, shotId: string, keyframeId: string) {
  const r = await req.post(`/api/shots/${shotId}/keyframes/${keyframeId}/choose`, { headers: await csrf(req), data: {} });
  expect(r.ok(), await r.text()).toBeTruthy();
}

/** Record a verdict through the API. */
export async function verdict(req: APIRequestContext, kind: string, id: string, v: "approved" | "rejected", reason?: string) {
  const r = await req.post(`/api/review/${kind}/${id}/verdict`, { headers: await csrf(req), data: { verdict: v, reason, note: "" } });
  expect(r.ok(), await r.text()).toBeTruthy();
}

/** Wait until the shot has `n` ready takes, polling the takes list (the user's own path); label order. */
export async function readyTakes(req: APIRequestContext, shotId: string, n: number): Promise<TakeRow[]> {
  let takes: TakeRow[] = [];
  await expect
    .poll(
      async () => {
        takes = (await (await req.get(`/api/shots/${shotId}/takes`)).json()).takes ?? [];
        return takes.filter((t) => t.state === "ready").length;
      },
      { timeout: 90_000 },
    )
    .toBeGreaterThanOrEqual(n);
  return takes.filter((t) => t.state === "ready").sort((a, b) => a.label.localeCompare(b.label));
}

/**
 * A solo project with one shot, a chosen and approved keyframe, and a free mock draft pair (takes A and B)
 * made through takes-and-edits' animate route, which the keyframe gate guards.
 */
export async function projectWithTakes(page: Page, title: string, code = "1A") {
  const p = await projectWithDrafts(page, title, 1, code);
  const req = page.request;
  const k = p.keyframes[0];
  // the keyframe's own check answers with the keyframe rubric; the takes' with the take rubric
  await checkSettled(req, "keyframe", k.id);
  judgeReplies("take");
  await setModel(req, p.projectId, "video_draft", "mock:video");
  await chooseKeyframe(req, p.shotId, k.id);
  await verdict(req, "keyframe", k.id, "approved");
  const q = await req.post(`/api/keyframes/${k.id}/pairs/quote`, { headers: await csrf(req), data: { tier: "draft" } });
  expect(q.ok(), await q.text()).toBeTruthy();
  expect((await q.json()).started, "a free mock pair starts at once").toBe(true);
  const takes = await readyTakes(req, p.shotId, 2);
  return { ...p, keyframeId: k.id, takes };
}
