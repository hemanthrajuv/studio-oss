// SPDX-License-Identifier: AGPL-3.0-or-later
// Shared setup for the pre-production e2e specs (preproduction-and-references, group 8).
//
// Needs the API and a worker (pools llm, gen, render) with the fake model adapter and the canned replies
// in e2e/fixtures/preproduction-replies.json:
//   STUDIO_LLM_ADAPTER=fake STUDIO_FAKE_REPLIES=$PWD/e2e/fixtures/preproduction-replies.json
// Projects are set up through the API (the writing flows have their own spec): Gate A passed with the
// premise, the fixture screenplay approved as the script, and (when asked) the breakdown run and approved.

import { readFileSync } from "node:fs";
import path from "node:path";
import zlib from "node:zlib";
import { expect, type APIRequestContext, type Page } from "@playwright/test";

export const PASSWORD = "correct horse battery";
export const JOB = 90_000;
export const SCRIPT = readFileSync(path.join(__dirname, "fixtures", "lamp.fountain"), "utf8");

export interface Account {
  email: string;
  csrf: string;
}

export function stamp() {
  return `${Date.now()}-${Math.floor(Math.random() * 1e6)}`;
}

export async function signup(request: APIRequestContext, who = "maker"): Promise<Account> {
  const email = `${who}-${stamp()}@studio.test`;
  const r = await request.post("/api/auth/signup", { data: { email, name: "Nell Maker", password: PASSWORD } });
  expect(r.status(), await r.text()).toBe(201);
  return { email, csrf: (await r.json()).csrf_token };
}

/** A fresh API session for an existing account (its own cookies and CSRF token). */
export async function apiSession(request: APIRequestContext, email: string): Promise<Account> {
  const r = await request.post("/api/auth/signin", { data: { email, password: PASSWORD } });
  expect(r.status(), await r.text()).toBe(200);
  return { email, csrf: (await r.json()).csrf_token };
}

export async function signIn(page: Page, email: string) {
  await page.goto("/signin");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).not.toHaveURL(/\/signin/);
}

type Json = Record<string, unknown>;

export function client(request: APIRequestContext, acct: Account) {
  const h = { "X-CSRF-Token": acct.csrf };
  const ok = async (r: Awaited<ReturnType<APIRequestContext["get"]>>, want?: number) => {
    const text = await r.text();
    if (want) expect(r.status(), text).toBe(want);
    else expect(r.ok(), `${r.url()} ${r.status()} ${text}`).toBeTruthy();
    return text ? JSON.parse(text) : undefined;
  };
  return {
    get: async (p: string) => ok(await request.get(`/api${p}`)),
    post: async (p: string, data?: Json, want?: number) => ok(await request.post(`/api${p}`, { data: data ?? {}, headers: h }), want),
    put: async (p: string, data?: Json) => ok(await request.put(`/api${p}`, { data: data ?? {}, headers: h })),
    patch: async (p: string, data?: Json) => ok(await request.patch(`/api${p}`, { data: data ?? {}, headers: h })),
    upload: async (p: string, name: string, mimeType: string, buffer: Buffer) =>
      ok(await request.post(`/api${p}`, { multipart: { file: { name, mimeType, buffer } }, headers: h }), 201),
  };
}

export type Client = ReturnType<typeof client>;

export async function createProject(c: Client, title = "The Lamp", template?: string): Promise<string> {
  const p = await c.post("/projects", template ? { title, template } : { title }, 201);
  return p.id as string;
}

async function tickAndApprove(c: Client, pid: string, kind: string, vid: string) {
  const stages = (await c.get(`/projects/${pid}/stages`)) as { id: string; kind: string; checklist: unknown[] }[];
  const st = stages.find((s) => s.kind === kind)!;
  for (let i = 0; i < st.checklist.length; i++) await c.put(`/projects/${pid}/stages/${st.id}/checks/${i}`, { checked: true });
  const r = await c.post(`/projects/${pid}/versions/${vid}/approve?pass_gate=true`);
  expect(r.gate?.passed, JSON.stringify(r.gate)).toBe(true);
}

/** Gate A passed and the fixture screenplay approved as the script. */
export async function withApprovedScript(c: Client, pid: string) {
  await c.post(`/projects/${pid}/writing/start`, { entry: "idea", text: "Lamp", brief: "" }, 201);
  const premise = await c.post(`/projects/${pid}/items/premise/versions`, { body: "A wife carries a lamp." }, 201);
  await tickAndApprove(c, pid, "premise", premise.id);
  const script = await c.post(`/projects/${pid}/items/script/versions`, { body: SCRIPT }, 201);
  await c.post(`/projects/${pid}/versions/${script.id}/approve`);
  return script.id as string;
}

export async function waitJob(c: Client, jobId: string, timeout = JOB) {
  const until = Date.now() + timeout;
  for (;;) {
    const j = await c.get(`/jobs/${jobId}`);
    if (j.state === "succeeded") return j;
    if (j.state === "failed" || j.state === "cancelled") throw new Error(`job ${jobId} ${j.state}: ${j.error}`);
    if (Date.now() > until) throw new Error(`job ${jobId} still ${j.state}`);
    await new Promise((r) => setTimeout(r, 500));
  }
}

/** Run the breakdown (fake model, canned fixture) and approve its latest version. */
export async function withApprovedBreakdown(c: Client, pid: string) {
  const est = await c.get(`/projects/${pid}/writing/estimate?action=breakdown`);
  const job = await c.post(`/projects/${pid}/breakdown/runs`, { max_cost_usd: est.included ? 0 : est.cost_usd }, 202);
  await waitJob(c, job.id);
  const bd = await c.get(`/projects/${pid}/breakdown`);
  await c.post(`/projects/${pid}/versions/${bd.version.id}/approve`);
  return bd;
}

/** A small generated PNG (8×8, one colour per seed): uploads in tests are never real photos. */
export function png(seed = 0): Buffer {
  const w = 8;
  const rgb = [(seed * 67) % 256, (seed * 131 + 40) % 256, (seed * 29 + 90) % 256];
  const raw = Buffer.alloc((w * 3 + 1) * w);
  for (let y = 0; y < w; y++) for (let x = 0; x < w; x++) rgb.forEach((v, k) => (raw[y * (w * 3 + 1) + 1 + x * 3 + k] = v));
  const chunk = (type: string, data: Buffer) => {
    const len = Buffer.alloc(4);
    len.writeUInt32BE(data.length);
    const td = Buffer.concat([Buffer.from(type, "ascii"), data]);
    const crc = Buffer.alloc(4);
    crc.writeUInt32BE(zlib.crc32(td) >>> 0);
    return Buffer.concat([len, td, crc]);
  };
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(w, 0);
  ihdr.writeUInt32BE(w, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 2; // truecolour
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk("IHDR", ihdr),
    chunk("IDAT", zlib.deflateSync(raw)),
    chunk("IEND", Buffer.alloc(0)),
  ]);
}

/** A generated click track as 16-bit mono WAV (a port of the API tests' audiofixtures.click_track):
 *  a click on every beat, the first beat of each bar louder and lower. Never real music. */
export function clickTrackWav({ bpm = 120, beatsPerBar = 4, bars = 10, leadIn = 0.5, sr = 22050 } = {}): Buffer {
  const period = 60 / bpm;
  const nBeats = bars * beatsPerBar;
  const total = leadIn + nBeats * period + 1;
  const y = new Float32Array(Math.floor(total * sr));
  const len = Math.floor(0.03 * sr);
  for (let i = 0; i < nBeats; i++) {
    const start = Math.floor((leadIn + i * period) * sr);
    for (let k = 0; k < len && start + k < y.length; k++) {
      const t = k / sr;
      const env = Math.exp(-t * 120);
      y[start + k] +=
        i % beatsPerBar === 0
          ? (0.9 * Math.sin(2 * Math.PI * 150 * t) + 0.3 * Math.sin(2 * Math.PI * 1000 * t)) * env
          : 0.35 * Math.sin(2 * Math.PI * 1600 * t) * env;
    }
  }
  const data = Buffer.alloc(y.length * 2);
  y.forEach((v, i) => data.writeInt16LE(Math.max(-32768, Math.min(32767, Math.round(v * 32767))), i * 2));
  const h = Buffer.alloc(44);
  h.write("RIFF", 0);
  h.writeUInt32LE(36 + data.length, 4);
  h.write("WAVE", 8);
  h.write("fmt ", 12);
  h.writeUInt32LE(16, 16);
  h.writeUInt16LE(1, 20); // PCM
  h.writeUInt16LE(1, 22); // mono
  h.writeUInt32LE(sr, 24);
  h.writeUInt32LE(sr * 2, 28);
  h.writeUInt16LE(2, 32);
  h.writeUInt16LE(16, 34);
  h.write("data", 36);
  h.writeUInt32LE(data.length, 40);
  return Buffer.concat([h, data]);
}

/** Set up the cards, draft one scene card with the fake model (its shot plans come from the breakdown's
 *  beats) and approve it. Returns the card key. */
export async function withApprovedSceneCard(c: Client, pid: string, sceneNumber = "1") {
  const cards = await c.post(`/projects/${pid}/cards/setup`);
  const bd = await c.get(`/projects/${pid}/breakdown`);
  const scene = (bd.elements as { id: string; kind: string; key: string; data: { id?: string } }[]).find(
    (e) => e.kind === "scene" && String(e.data.id ?? e.key) === sceneNumber,
  )!;
  const card = (cards.cards as { key: string; element_id: string | null; kind: string }[]).find((x) => x.kind === "scene" && x.element_id === scene.id)!;
  const key = encodeURIComponent(card.key);
  const est = await c.get(`/projects/${pid}/cards/${key}/estimate`);
  const job = await c.post(`/projects/${pid}/cards/${key}/drafts`, { max_cost_usd: est.included ? 0 : est.cost_usd }, 202);
  await waitJob(c, job.id);
  const detail = await c.get(`/projects/${pid}/cards/${key}`);
  const latest = (detail.versions as { id: string; n: number }[]).at(-1)!;
  await c.post(`/projects/${pid}/versions/${latest.id}/approve`);
  return card.key as string;
}
