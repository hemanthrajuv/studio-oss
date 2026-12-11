// SPDX-License-Identifier: AGPL-3.0-or-later
import { expect, test } from "@playwright/test";
import { clickTrackWav, client, createProject, JOB, signIn, signup, type Account } from "./prepro-helpers";

// 8.5 Music grid (preproduction-and-references). Needs the API and a worker with the render pool (librosa).
// A generated 120 BPM 4/4 click track with a 0.5 s lead-in: with the grid offset at 0.5 s the bars fall on
// 0, 2, 4, 6 … s of film time. Three shots of 1.7, 2.6 and 3.1 s (cuts at 1.7, 4.3, 7.4) snap to the bars
// at 2, 4 and 8 s, so their lengths become 2, 2 and 4; undo puts 1.7, 2.6 and 3.1 back.

test.describe.configure({ mode: "serial", timeout: 240_000 });

let acct: Account;
let musicVideo = "";
let shortFilm = "";

test.beforeAll(async ({ request }) => {
  acct = await signup(request, "music");
  const c = client(request, acct);
  const templates = (await c.get("/project-templates")) as { id: string; key?: string; name: string }[];
  const mv = templates.find((t) => t.key === "music-video" || t.id === "music-video" || t.name === "Music video")!;
  musicVideo = await createProject(c, "Pit Song", mv.id);
  shortFilm = await createProject(c, "The Lamp");
  for (const [code, seconds] of [["1A", 1.7], ["1B", 2.6], ["1C", 3.1]] as const)
    await c.post(`/projects/${musicVideo}/shots`, { code, seconds, action: `Shot ${code}` }, 201);
});

test("8.5 music grid: analyse a click track, set the grid, snap to bars, then undo", async ({ page }) => {
  await signIn(page, acct.email);

  // a short film has no music stage: no rail link, and the page says why
  await page.goto(`/p/${shortFilm}/music`);
  await expect(page.getByRole("navigation", { name: "Project" }).getByRole("link", { name: "Music" })).toHaveCount(0);
  await expect(page.getByText("This project has no music stage.")).toBeVisible();

  await page.goto(`/p/${musicVideo}`);
  await page.getByRole("navigation", { name: "Project" }).getByRole("link", { name: "Music" }).click();
  const mp = page.getByTestId("music-page");
  await expect(mp.getByRole("heading", { name: "Music" })).toBeVisible();

  await mp.getByLabel("Audio file").setInputFiles({ name: "click.wav", mimeType: "audio/wav", buffer: clickTrackWav() });
  await expect(mp.getByTestId("track-state")).toHaveText("analysed", { timeout: JOB });
  const tempo = Number(await mp.getByTestId("tempo").textContent());
  expect(Math.abs(tempo - 120)).toBeLessThanOrEqual(1);
  expect(Number(await mp.getByTestId("bars").textContent())).toBeGreaterThanOrEqual(9);
  expect(await mp.getByTestId("waveform").locator(".mark.bar").count()).toBeGreaterThanOrEqual(9);

  // the grid starts where the film starts: 0.5 s into the song
  await mp.getByLabel("Film starts at (seconds into the song)").fill("0.5");
  await mp.getByRole("button", { name: "Use as the beat grid" }).click();
  await expect(mp.getByRole("button", { name: "This is the grid" })).toBeVisible();

  const secs = () => mp.getByTestId("shot-lengths").getByTestId("seconds");
  await expect(secs().nth(0)).toHaveText("1.70");

  await mp.getByRole("button", { name: "Snap to bars" }).click();
  await expect(secs().nth(0)).toContainText("2.00");
  await expect(secs().nth(1)).toContainText("2.00");
  await expect(secs().nth(2)).toContainText("4.00");
  await expect(secs().nth(0)).toContainText("(was 1.70)");
  // every cut is on a bar line: 2, 4 and 8 s
  const c = client(page.request, acct);
  const grid = await c.get(`/projects/${musicVideo}/beat-grid`);
  const shots = (await c.get(`/projects/${musicVideo}/shots`)) as { seconds: number }[];
  let t = 0;
  for (const s of shots) {
    t += s.seconds;
    expect((grid.downbeats as number[]).some((d) => Math.abs(d - t) < 0.06), `cut at ${t}`).toBe(true);
  }

  await mp.getByRole("button", { name: "Undo snap" }).click();
  await expect(secs().nth(0)).toHaveText("1.70");
  await expect(secs().nth(1)).toHaveText("2.60");
  await expect(secs().nth(2)).toHaveText("3.10");

  // the grid and lengths survive a reload
  await page.reload();
  await expect(mp.getByTestId("track-state")).toHaveText("analysed");
  await expect(mp.getByRole("button", { name: "This is the grid" })).toBeVisible();
  await expect(secs().nth(1)).toHaveText("2.60");
});
