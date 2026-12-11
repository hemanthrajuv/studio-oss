// SPDX-License-Identifier: AGPL-3.0-or-later
import { expect, test, type Page } from "@playwright/test";

// Writing stages (development-stages, tasks 8.1–8.5). Needs the API and a worker (pools llm, gen) running
// with the fake model adapter and canned replies:
//   STUDIO_LLM_ADAPTER=fake STUDIO_FAKE_REPLIES=$PWD/e2e/fixtures/writing-replies.json
// The flows run in order on one solo account and one project: idea → loglines → premise → Gate A →
// draft → hand edit → compare → critique → keep a gap open → read aloud.

const stamp = `${Date.now()}-${Math.floor(Math.random() * 1e6)}`;
const email = `writer-${stamp}@studio.test`;
const password = "correct horse battery";
let projectId = "";

// Jobs stream through the worker and a remote database, so model runs can take tens of seconds here.
const JOB = 90_000;
test.describe.configure({ mode: "serial", timeout: 240_000 });

async function signIn(page: Page) {
  await page.goto("/signin");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).not.toHaveURL(/\/signin/);
}

test.beforeAll(async ({ request }) => {
  const r = await request.post("/api/auth/signup", { data: { email, name: "Nell Writer", password } });
  expect(r.status()).toBe(201);
  const me = await r.json();
  const p = await request.post("/api/projects", { data: { title: "The Count" }, headers: { "X-CSRF-Token": me.csrf_token } });
  expect(p.status()).toBe(201);
  projectId = (await p.json()).id;
});

test("8.1 start from an idea, generate loglines and choose one", async ({ page }) => {
  await signIn(page);
  await page.goto(`/p/${projectId}/brainstorm`);
  const sheet = page.getByTestId("start-sheet");
  await expect(sheet).toBeVisible();
  await sheet.getByRole("button", { name: "Start from this idea" }).click();
  await expect(page.getByText("Write the idea first.")).toBeVisible(); // empty text refused
  await sheet.getByLabel("Idea").fill("A night guard counts the cars that never come back");
  await sheet.getByLabel("Standing brief").fill("Set in Bengaluru, English dialogue, no voiceover");
  await sheet.getByRole("button", { name: "Start from this idea" }).click();

  const board = page.getByTestId("brainstorm");
  await expect(board).toBeVisible();
  // the quote is shown before the run (fake adapter: included)
  const more = board.getByRole("button", { name: /More loglines · included/ });
  await expect(more).toBeEnabled();
  await more.click();
  const model = board.locator('.icard[data-by="model"]');
  await expect(model).toHaveCount(5, { timeout: JOB });
  await expect(model.first()).toContainText("Model");

  // a card of my own, a vote, then choose a model suggestion
  await board.getByLabel("Your logline").fill("Twelve hooks, one night, one mother.");
  await board.getByRole("button", { name: "Add card" }).click();
  await expect(board.locator('.icard[data-by="person"]')).toContainText("Twelve hooks, one night, one mother.");
  const first = model.filter({ hasText: "must choose between the count and her son" });
  await first.getByRole("button", { name: "Vote for this logline" }).click();
  await expect(first.getByRole("button", { name: "Take back your vote" })).toContainText("1");
  await first.getByRole("button", { name: "Choose" }).click();
  const chosen = board.locator(".icard[data-chosen]");
  await expect(chosen).toHaveCount(1);
  await expect(chosen).toContainText("must choose between the count and her son");
  await chosen.getByRole("button", { name: "History" }).click();
  await expect(page.getByTestId("idea-history")).toContainText("chose it");
});

test("8.2 solo maker writes a premise, ticks Gate A, approves and sees Gate A passed on the desk", async ({ page }) => {
  await signIn(page);
  await page.goto(`/p/${projectId}/premise`);
  const pageEl = page.getByTestId("premise-page");
  await pageEl.getByRole("button", { name: /Write the premise · included/ }).click();
  const doc = pageEl.getByTestId("prose");
  await expect(doc.getByRole("heading", { name: "The one-sentence ache" })).toBeVisible({ timeout: JOB });
  for (const h of ["Send test", "Logline", "The irony engine", "The bookend", "The clip", "The people", "Shape", "Format & feel", "Choices I made"])
    await expect(doc.getByRole("heading", { name: h })).toBeVisible();
  await expect(pageEl.getByRole("navigation", { name: "Versions" })).toContainText("model");

  // tick every Gate A box, then one press approves and passes the gate
  const gate = pageEl.getByTestId("gate-premise");
  const boxes = gate.getByRole("checkbox");
  await expect(boxes.first()).toBeVisible();
  const n = await boxes.count();
  for (let i = 0; i < n; i++) {
    await boxes.nth(i).check();
    await expect(boxes.nth(i)).toBeChecked();
  }
  await pageEl.getByRole("button", { name: "Approve and pass Gate A" }).click();
  await expect(pageEl.getByTestId("approved-stamp")).toBeVisible();

  await page.goto(`/p/${projectId}`);
  await expect(page.getByTestId("desk").getByRole("button", { name: /Gate A ✓/ })).toBeVisible();
});

test("8.3 draft, hand edit, and compare the two versions", async ({ page }) => {
  await signIn(page);
  await page.goto(`/p/${projectId}/script`);
  const sp = page.getByTestId("script-page");
  await sp.getByRole("button", { name: /Draft the script · included/ }).click();
  await expect(sp.getByTestId("screenplay")).toContainText("EXT. MINE YARD - NIGHT", { timeout: JOB });
  await expect(sp.getByTestId("changes")).toContainText("Opens in the kitchen");
  // version 1 is white pages
  await expect(sp.locator(".page-head")).toContainText("white pages");

  await sp.getByRole("button", { name: "Edit", exact: true }).click();
  const editor = sp.getByLabel("Fountain text");
  const body = await editor.inputValue();
  await editor.fill(body.replace("Nell steps past the tape.", "Nell walks straight to the board."));
  await sp.getByLabel("Name (optional)").fill("Table read");
  await sp.getByRole("button", { name: "Save as new version" }).click();
  await expect(sp.locator(".page-head")).toContainText("version 2");
  await expect(sp.locator(".page-head")).toContainText("“Table read”");
  await expect(sp.locator(".page-head")).toContainText("blue pages");
  await expect(sp.getByTestId("screenplay")).toContainText("Nell walks straight to the board.");

  await sp.getByRole("button", { name: "Compare" }).click();
  const diff = sp.getByTestId("diff");
  await expect(diff.locator('[data-op="remove"]')).toContainText("Nell steps past the tape.");
  await expect(diff.locator('[data-op="add"]')).toContainText("Nell walks straight to the board.");
});

test("8.4 critique a draft, click a note, keep a gap open", async ({ page }) => {
  await signIn(page);
  await page.goto(`/p/${projectId}/script`);
  const sp = page.getByTestId("script-page");
  await sp.getByRole("button", { name: /Critique version 2 · included/ }).click();
  // the finished critique opens by itself, and the round shows it in the rail
  const view = page.getByTestId("critique-view");
  await expect(view).toBeVisible({ timeout: JOB });
  await expect(page).toHaveURL(/mode=critique/);
  await expect(view.getByTestId("rubric")).toContainText("story-rubric");
  await expect(view.getByTestId("not-located")).toContainText("She never cries");
  const note = view.getByTestId("critique-notes").locator("li.cnote").first();
  const line = await note.getAttribute("data-line");
  await note.click();
  const target = page.locator(`#s-L${line}`);
  await expect(target).toBeInViewport();
  await expect(target).toHaveClass(/focus|flash/);

  await view.getByRole("tab", { name: "Critique" }).click();
  const gaps = view.getByTestId("gaps");
  const row = gaps.locator("tr", { hasText: "What happened to the twelfth miner?" });
  await row.getByRole("button", { name: "Keep open" }).click();
  await expect(row).toContainText("kept open");
  await expect(view.getByTestId("facts-panel").locator('[data-group="kept-open"]')).toContainText("What happened to the twelfth miner?");
});

test("8.5 read aloud from scene 2, highlight moves, speed 1.3× persists", async ({ page }) => {
  // stub speechSynthesis: each utterance "ends" after 400 ms; the rates used are recorded
  await page.addInitScript(() => {
    const spoken: { text: string; rate: number }[] = [];
    (window as unknown as { __spoken: typeof spoken }).__spoken = spoken;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const synth = {
      speaking: false,
      pending: false,
      paused: false,
      speak(u: SpeechSynthesisUtterance) {
        spoken.push({ text: u.text, rate: u.rate });
        timer = setTimeout(() => u.onend?.(new Event("end") as SpeechSynthesisEvent), 400);
      },
      cancel() {
        if (timer) clearTimeout(timer);
      },
      pause() {},
      resume() {},
      getVoices: () => [],
      addEventListener() {},
      removeEventListener() {},
    };
    Object.defineProperty(window, "speechSynthesis", { value: synth, configurable: true });
  });
  await signIn(page);
  await page.goto(`/p/${projectId}/script`);
  const sp = page.getByTestId("script-page");
  const scene2 = sp.locator('.fx-scene[data-scene="2"]');
  await scene2.hover();
  await scene2.getByRole("button", { name: "Listen from here" }).click();

  const bar = page.getByTestId("listenbar");
  await expect(bar).toBeVisible();
  await expect(scene2).toHaveClass(/reading/);
  const startIndex = Number(await bar.getAttribute("data-index"));
  // the highlight moves on as each paragraph ends
  await expect.poll(async () => Number(await bar.getAttribute("data-index"))).toBeGreaterThan(startIndex);
  await expect(scene2).not.toHaveClass(/reading/);
  await expect(sp.locator(".reading").first()).toBeInViewport();

  await bar.getByLabel("Speed").selectOption("1.3");
  await expect.poll(() => page.evaluate(() => (window as unknown as { __spoken: { rate: number }[] }).__spoken.at(-1)?.rate ?? 0)).toBeCloseTo(1.3, 5); // utterance rates are 32-bit floats
  await bar.getByRole("button", { name: "Stop listening" }).click();

  await page.reload();
  await page.getByTestId("script-page").getByRole("button", { name: "▶ Listen" }).click();
  await expect(page.getByTestId("listenbar").getByLabel("Speed")).toHaveValue("1.3");
  await expect.poll(() => page.evaluate(() => (window as unknown as { __spoken: { rate: number }[] }).__spoken.at(-1)?.rate ?? 0)).toBeCloseTo(1.3, 5); // utterance rates are 32-bit floats
});
