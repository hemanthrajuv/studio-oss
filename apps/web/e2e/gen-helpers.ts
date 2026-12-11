// SPDX-License-Identifier: AGPL-3.0-or-later
import { expect, type APIRequestContext, type Page } from "@playwright/test";

// Shared setup for the generation-core e2e specs (10.2, 10.3).

export const password = "correct horse battery";

export async function signUp(page: Page, name: string, email: string) {
  await page.goto("/signup");
  await page.getByLabel("Your name").fill(name);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: new RegExp(`, ${name.split(" ")[0]}\\.$`) })).toBeVisible();
}

export async function newProject(page: Page, title: string) {
  await page.getByRole("button", { name: "New project" }).first().click();
  const dialog = page.getByRole("dialog", { name: "New project" });
  await dialog.getByLabel("Working title").fill(title);
  await dialog.getByRole("button", { name: "Create project" }).click();
  await expect(page).toHaveURL(/\/p\/[0-9a-f-]+$/);
  return page.url().split("/p/")[1];
}

export async function csrf(req: APIRequestContext): Promise<Record<string, string>> {
  const me = await (await req.get("/api/auth/me")).json();
  return { "X-CSRF-Token": me.csrf_token };
}

/** The owner passes the References gate "anyway": Gate D is the nearest gate before generation. */
export async function openGateD(req: APIRequestContext, projectId: string) {
  const h = await csrf(req);
  const stages: { id: string; kind: string; gate: string | null; state: string }[] = await (
    await req.get(`/api/projects/${projectId}/stages`)
  ).json();
  for (const s of stages) {
    if (!s.gate || s.kind !== "references" || s.state === "passed") continue;
    const r = await req.post(`/api/projects/${projectId}/stages/${s.id}/pass`, {
      headers: h,
      data: { anyway: true, reason: "end-to-end test" },
    });
    expect(r.ok(), `pass ${s.kind}: ${await r.text()}`).toBeTruthy();
  }
}

export async function makeShot(req: APIRequestContext, projectId: string, code: string) {
  const r = await req.post(`/api/projects/${projectId}/shots`, {
    headers: await csrf(req),
    data: {
      code,
      action: "Mira waits at the bus stop",
      keyframe_prompt: "Mira waits alone at a rain-soaked bus stop at night, sodium light",
      size: "medium",
      lens_mm: 35,
    },
  });
  expect(r.ok(), await r.text()).toBeTruthy();
  return (await r.json()).id as string;
}

export async function setModel(req: APIRequestContext, projectId: string, step: string, model_id: string, params = {}) {
  const r = await req.put(`/api/projects/${projectId}/settings/models`, {
    headers: await csrf(req),
    data: { step, model_id, params },
  });
  expect(r.ok(), await r.text()).toBeTruthy();
}


/** Quote drafts for a shot through the API; a free model starts them at once. */
export async function startDrafts(req: APIRequestContext, shotId: string, count = 1) {
  const r = await req.post(`/api/shots/${shotId}/keyframes/quote`, {
    headers: await csrf(req),
    data: { count, chips: [], via: "app" },
  });
  expect(r.ok(), await r.text()).toBeTruthy();
  const body = await r.json();
  expect(body.started, "a free mock quote starts at once").toBe(true);
  return body;
}
