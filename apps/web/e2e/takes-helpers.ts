// SPDX-License-Identifier: AGPL-3.0-or-later
import { expect, type APIRequestContext, type Page } from "@playwright/test";
import { csrf, makeShot, newProject, openGateD, setModel, signUp } from "./gen-helpers";

// Shared setup for the takes-and-edits e2e specs (9.1-9.3). Everything runs on the mock provider (and the
// fake language model and fake blocking sandbox of a STUDIO_ENV=test stack); no paid provider is called.

export { csrf };

/** A paid mock price, so every paid action shows its quote and waits for an explicit yes. */
export const PRICE = 0.05;

export async function poll<T>(fn: () => Promise<T>, ok: (v: T) => boolean, what: string, timeout = 30_000): Promise<T> {
  const until = Date.now() + timeout;
  let last: T | undefined;
  while (Date.now() < until) {
    last = await fn();
    if (ok(last)) return last;
    await new Promise((r) => setTimeout(r, 400));
  }
  throw new Error(`timed out waiting for ${what}: ${JSON.stringify(last)}`);
}

export async function patchShot(req: APIRequestContext, shotId: string, data: Record<string, unknown>) {
  const r = await req.patch(`/api/shots/${shotId}`, { headers: await csrf(req), data });
  expect(r.ok(), await r.text()).toBeTruthy();
}

/** Free keyframe drafts for the shot (the mock image model), wait for them, return their ids in order. */
export async function readyKeyframes(req: APIRequestContext, shotId: string, count = 1): Promise<string[]> {
  const r = await req.post(`/api/shots/${shotId}/keyframes/quote`, { headers: await csrf(req), data: { count, chips: [], via: "app" } });
  expect(r.ok(), await r.text()).toBeTruthy();
  const ks = await poll(
    async () => (await (await req.get(`/api/shots/${shotId}/keyframes`)).json()) as { id: string; state: string }[],
    (ks) => ks.length >= count && ks.every((k) => k.state === "ready"),
    "keyframes ready",
  );
  return ks.map((k) => k.id);
}

/** Choose the keyframe for the shot and sign it off (review-and-approval's keyframe gate guards Animate). */
export async function chooseKeyframe(req: APIRequestContext, shotId: string, keyframeId: string) {
  const h = await csrf(req);
  const r = await req.post(`/api/shots/${shotId}/keyframes/${keyframeId}/choose`, { headers: h });
  expect(r.ok(), await r.text()).toBeTruthy();
  const v = await req.post(`/api/review/keyframe/${keyframeId}/verdict`, { headers: h, data: { verdict: "approved", note: "" } });
  expect(v.ok(), await v.text()).toBeTruthy();
}

/**
 * A signed-up owner with a project past Gate D, mock models for every step (video and edits at a paid
 * mock price), and shot `code` with a chosen keyframe.
 */
export async function shotWithKeyframe(page: Page, who: string, code = "1A", pairType: "cut_inside" | "take_whole" = "cut_inside", keyframeCount = 1) {
  await signUp(page, who, `${who.toLowerCase().replace(/\W+/g, "-")}-${Date.now()}@example.com`);
  const projectId = await newProject(page, `Takes ${who}`);
  const req = page.request;
  await openGateD(req, projectId);
  await setModel(req, projectId, "keyframe_draft", "mock:image");
  await setModel(req, projectId, "video_draft", "mock:video", { mock_price_usd: PRICE });
  await setModel(req, projectId, "image_edit", "mock:image", { mock_price_usd: PRICE });
  const shotId = await makeShot(req, projectId, code);
  await patchShot(req, shotId, { pair_type: pairType });
  const [k] = await readyKeyframes(req, shotId, keyframeCount);
  await chooseKeyframe(req, shotId, k);
  return { projectId, shotId, keyframeId: k, req };
}

/** Animate a pair through the API and accept its quote; wait until takes A and B are ready. */
export async function readyPair(req: APIRequestContext, shotId: string) {
  const h = await csrf(req);
  const r = await req.post(`/api/shots/${shotId}/pairs/quote`, { headers: h, data: { tier: "draft", via: "app" } });
  expect(r.ok(), await r.text()).toBeTruthy();
  const q = await r.json();
  if (!q.started) {
    const a = await req.post(`/api/quotes/${q.quote.id}/accept`, { headers: h, data: { acknowledged: [], via: "app" } });
    expect(a.ok(), await a.text()).toBeTruthy();
  }
  const takes = await poll(
    async () => (await (await req.get(`/api/shots/${shotId}/takes`)).json()) as { takes: { id: string; slot: string | null; state: string }[] },
    (d) => d.takes.filter((t) => t.slot).length === 2 && d.takes.every((t) => t.state === "ready"),
    "takes A and B ready",
  );
  return takes.takes;
}

/** The current time of each `<video>` inside a locator, in order. */
export async function videoTimes(page: Page, testIds: string[]): Promise<number[]> {
  return page.evaluate(
    (ids) => ids.map((id) => (document.querySelector(`[data-testid="${id}"] video`) as HTMLVideoElement | null)?.currentTime ?? -1),
    testIds,
  );
}
