// SPDX-License-Identifier: AGPL-3.0-or-later
import { expect, test } from "@playwright/test";
import { PRICE, shotWithKeyframe, videoTimes } from "./takes-helpers";

// takes-and-edits 9.1: the Takes tab. Animate the chosen keyframe as a pair (one paid quote, explicit yes),
// play the pair side by side with linked controls, keep two ranges as selects, cut them into a take,
// choose it, and see the storyboard card show the chosen take and "3 takes". Mock clips (1 s each).

test("9.1 animate a pair, set two ranges, render selects, choose, storyboard shows the chosen take and 3 takes", async ({ page }) => {
  const { projectId, shotId } = await shotWithKeyframe(page, "Tess Okafor");

  await page.goto(`/p/${projectId}/shots/${shotId}`);
  await page.getByRole("navigation", { name: "Shot views" }).getByRole("link", { name: "Takes" }).click();
  await expect(page).toHaveURL(new RegExp(`/shots/${shotId}/takes$`));
  const view = page.getByTestId("takes-view");
  await expect(view.getByTestId("take-count")).toHaveText("0 takes");

  // Animate: one quote covers two takes; nothing runs before the yes.
  await view.getByRole("button", { name: "Animate a pair" }).click();
  const dialog = page.getByTestId("quote-dialog");
  await expect(dialog).toBeVisible();
  const total = `$${(2 * PRICE).toFixed(2)}`;
  await expect(dialog.getByTestId("quote-total")).toHaveText(total);
  await dialog.getByRole("button", { name: `Run for ${total}` }).click();
  await expect(dialog).toBeHidden();

  // Takes A and B arrive side by side.
  const pair = view.getByTestId("pair");
  await expect(pair.getByTestId("take-A").locator("video")).toBeVisible({ timeout: 30_000 });
  await expect(pair.getByTestId("take-B").locator("video")).toBeVisible({ timeout: 30_000 });
  await expect(view.getByTestId("take-count")).toHaveText("2 takes");
  await page.waitForFunction(() => [...document.querySelectorAll('[data-testid="pair"] video')].every((v) => (v as HTMLVideoElement).readyState >= 1));

  // Linked controls: scrubbing moves both takes to the same time.
  await pair.getByRole("slider", { name: "Scrub both takes" }).fill("0.5");
  await expect.poll(() => videoTimes(page, ["take-A", "take-B"])).toEqual([0.5, 0.5]);
  await expect(pair.getByTestId("pair-time")).toHaveText("0.50 s");

  // Selects: 0.0–0.5 s of A, then 0.25–1.0 s of B (in that order).
  await pair.getByRole("button", { name: "Add range from take A" }).click();
  await pair.getByLabel("Range 1 in", { exact: true }).fill("0");
  await pair.getByLabel("Range 1 out", { exact: true }).fill("0.5");
  await pair.getByRole("button", { name: "Add range from take B" }).click();
  await pair.getByLabel("Range 2 in", { exact: true }).fill("0.25");
  await pair.getByLabel("Range 2 out", { exact: true }).fill("1");
  await expect(pair.getByTestId("selects-total")).toHaveText("1.25 s");
  await pair.getByRole("button", { name: "Save selects" }).click();
  await expect(pair.getByText("Saved.")).toBeVisible();

  // Cut them into one take (free, no quote); it opens in view when ready.
  await pair.getByRole("button", { name: "Cut selects into a take" }).click();
  const strip = view.getByTestId("takes-strip");
  const selectsTake = strip.getByRole("listitem", { name: /^Take 2 \(selects\), ready/ });
  await expect(selectsTake).toBeVisible({ timeout: 30_000 });
  await selectsTake.click();
  await expect(view.getByTestId("take-detail").locator("video")).toBeVisible();
  await expect(view.getByTestId("take-lineage")).toContainText("Take 2 (selects) · selects");

  // Choose it as the shot's take.
  await view.getByRole("button", { name: "Choose this take" }).click();
  await expect(strip.getByRole("listitem", { name: /^Take 2 \(selects\) \(chosen\)/ })).toBeVisible();
  await expect(view.getByTestId("chosen-take")).toContainText("Take 2 (selects)");
  await expect(view.getByTestId("chosen-take")).toContainText("saved by selects");
  await expect(view.getByTestId("take-count")).toHaveText("3 takes");

  // The storyboard card shows the chosen take and the number of takes.
  await page.goto(`/p/${projectId}/storyboard`);
  const card = page.locator('[data-shot="1A"]');
  await expect(card.getByTestId("sb-takes")).toHaveText("Take 2 chosen · 3 takes");
});
