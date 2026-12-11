// SPDX-License-Identifier: AGPL-3.0-or-later
import { expect, test } from "@playwright/test";
import { setModel } from "./gen-helpers";
import { PRICE, csrf, shotWithKeyframe } from "./takes-helpers";

// takes-and-edits 9.3: the Sound page and the Blocking panel, on the mock audio model and the fake
// language model + fake blocking sandbox. Design a voice (three candidates, one paid quote), keep one;
// generate one line cloned from it and play it; draft blocking, render it in the sandbox, and see the
// render attached to the shot's references as composition.

test("9.3 design and keep a voice, generate a line and play it, run blocking and see the render in references", async ({ page }) => {
  const { projectId, shotId, req } = await shotWithKeyframe(page, "Ola Brandt");
  await setModel(req, projectId, "voice", "mock:audio", { mock_price_usd: PRICE });
  const h = await csrf(req);
  const c = await req.post("/api/library/assets", { headers: h, data: { kind: "character", name: "Mira", project_id: projectId } });
  expect(c.ok(), await c.text()).toBeTruthy();
  const mira = (await c.json()).id as string;
  const l = await req.post(`/api/projects/${projectId}/voice-lines`, {
    headers: h,
    data: { text: "I missed it again.", direction: "quietly, to herself", character_asset_id: mira },
  });
  expect(l.ok(), await l.text()).toBeTruthy();

  // ---- voice: describe, design three takes (one quote), keep one --------------------------------
  await page.goto(`/p/${projectId}`);
  await page.getByRole("navigation", { name: "Project" }).getByRole("link", { name: "Sound" }).click();
  const sound = page.getByTestId("sound-page");
  const card = sound.getByRole("region", { name: "Mira's voice" });
  await card.getByRole("textbox", { name: "Mira's voice description" }).fill("Late twenties, low and dry, Glaswegian, unhurried.");
  await card.getByRole("button", { name: "Save description" }).click();
  await card.getByRole("button", { name: /^Design Mira.s voice$/ }).click();

  const dialog = page.getByTestId("quote-dialog");
  await expect(dialog).toBeVisible();
  const total = `$${(3 * PRICE).toFixed(2)}`;
  await expect(dialog.getByTestId("quote-total")).toHaveText(total);
  await dialog.getByRole("button", { name: `Run for ${total}` }).click();
  await expect(dialog).toBeHidden();

  await expect(card.getByTestId("voice-candidate")).toHaveCount(3, { timeout: 30_000 });
  await card.getByRole("button", { name: "Keep take 1" }).click();
  await expect(card.getByText("voice v1 kept")).toBeVisible();
  await expect(card.getByRole("button", { name: "Play Mira's voice reference" })).toBeVisible();

  // ---- line: generate from the kept voice (one quote), then play it ----------------------------
  await sound.getByRole("tab", { name: "Lines" }).click();
  const row = sound.getByTestId("voice-line").first();
  await expect(row.getByRole("textbox", { name: "Text of line 1" })).toHaveValue("I missed it again.");
  await row.getByRole("button", { name: "Generate" }).click();
  await expect(dialog).toBeVisible();
  await expect(dialog.getByTestId("quote-total")).toHaveText(`$${PRICE.toFixed(2)}`);
  await dialog.getByRole("button", { name: `Run for $${PRICE.toFixed(2)}` }).click();
  await expect(dialog).toBeHidden();

  const clip = row.getByTestId("audio-clip");
  await expect(clip).toHaveAttribute("data-state", "ready", { timeout: 30_000 });
  const audio = clip.locator("audio");
  await expect(audio).toHaveAttribute("src", /.+/);
  await audio.evaluate((a: HTMLAudioElement) => {
    a.addEventListener("playing", () => a.setAttribute("data-played", "yes"), { once: true });
  });
  await clip.getByRole("button", { name: "Play line 1 take 1" }).click();
  await expect(audio).toHaveAttribute("data-played", "yes");
  await clip.getByRole("button", { name: "Choose" }).click();
  await expect(clip.getByText("chosen")).toBeVisible();

  // ---- blocking: draft the script, render it in the (fake) sandbox, find it in references ----------
  await page.goto(`/p/${projectId}/shots/${shotId}`);
  await page.getByRole("navigation", { name: "Shot views" }).getByRole("link", { name: "Blocking" }).click();
  const panel = page.getByTestId("blocking-panel");
  await panel.getByRole("button", { name: "Draft blocking" }).click();
  // the script is written, checked against the allowlist and run in the sandbox in one go
  await expect(panel.getByTestId("blocking-state")).toHaveText("Rendered", { timeout: 30_000 });
  await expect(panel.getByRole("textbox", { name: "Blocking script" })).toHaveValue(/import bpy/);
  await expect(panel.getByTestId("blocking-render").getByRole("img", { name: "1A blocking v1" })).toBeVisible();
  await expect(panel.getByTestId("blocking-attached")).toContainText("references as composition");

  await panel.getByRole("link", { name: "See references" }).click();
  await expect(page).toHaveURL(new RegExp(`/shots/${shotId}$`));
  await expect(page.getByTestId("shot-refs").getByRole("img", { name: "composition reference" })).toBeVisible();
});
