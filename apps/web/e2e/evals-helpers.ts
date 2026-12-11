// SPDX-License-Identifier: AGPL-3.0-or-later
import { copyFileSync } from "node:fs";
import path from "node:path";
import { expect, type APIRequestContext } from "@playwright/test";
import { csrf } from "./gen-helpers";

// Shared setup for the evals-and-arena web specs (st-llweb).

export const KEY = "keyframe.still";
export const VARS = {
  style: "Photoreal",
  framing: "Close-up",
  subject: "Mira",
  action: "kneels by the lamp",
  gaze: "the lamp",
  setting: "A mine tunnel",
  light: "Lamp light",
};

/** The worker's fake model answers (patterns.suggest, evals.score) come from this file; see the spec headers. */
export function cannedReplies() {
  const to = process.env.E2E_FAKE_REPLIES || path.resolve(__dirname, "../../../recordings/llweb-fake-replies.json");
  copyFileSync(path.resolve(__dirname, "fixtures", "llweb-replies.json"), to);
}

/** A company eval set for keyframe.still with `cases` cases whose variables fill the prompt. */
export async function evalSet(req: APIRequestContext, name: string, cases: number): Promise<string> {
  const s = await req.post("/api/eval-sets", { headers: await csrf(req), data: { name, prompt_key: KEY } });
  expect(s.ok(), await s.text()).toBeTruthy();
  const id = (await s.json()).id as string;
  for (let i = 0; i < cases; i++) {
    const c = await req.post(`/api/eval-sets/${id}/cases`, {
      headers: await csrf(req),
      data: { variables: { ...VARS, action: `${VARS.action} ${i + 1}` }, human_verdict: i % 2 ? "approved" : "rejected" },
    });
    expect(c.ok(), await c.text()).toBeTruthy();
  }
  return id;
}

/** Starts a variant run of keyframe.still (variants A and B, both on the mock provider) and returns its id. */
export async function variantRun(req: APIRequestContext, setId: string, projectId: string): Promise<string> {
  const q = await req.post("/api/evals/quote", {
    headers: await csrf(req),
    data: { prompt_key: KEY, eval_set: setId, project_id: projectId, variants: [{ key: "A", model: "mock:image" }, { key: "B", model: "mock:image" }] },
  });
  expect(q.ok(), await q.text()).toBeTruthy();
  const r = await req.post("/api/evals/runs", { headers: await csrf(req), data: { quote_id: (await q.json()).quote_id } });
  expect(r.ok(), await r.text()).toBeTruthy();
  return (await r.json()).id as string;
}
