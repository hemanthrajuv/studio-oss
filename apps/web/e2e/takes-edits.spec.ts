// SPDX-License-Identifier: AGPL-3.0-or-later
import { expect, test } from "@playwright/test";
import { setModel } from "./gen-helpers";
import { PRICE, patchShot, readyPair, shotWithKeyframe } from "./takes-helpers";

// takes-and-edits 9.2: edits instead of re-renders. Batch-edit two keyframes with one instruction (one
// quote, explicit yes, before/after per picture); retrim a take from the salvage drawer (free, a new take
// made from it); and on a shot marked as carrying on-screen text, see flip blocked with its reason.

test("9.2 batch edit two keyframes, retrim a take via salvage, flip blocked on a shot with text", async ({ page }) => {
  const { projectId, shotId, req } = await shotWithKeyframe(page, "Bea Lindqvist", "1A", "cut_inside", 2);

  // ---- batch edit: pick both keyframes, one instruction, one quote ------------------------------------
  await page.goto(`/p/${projectId}/shots/${shotId}`);
  const edit = page.getByRole("region", { name: "Edit" });
  await expect(edit.getByRole("checkbox")).toHaveCount(2);
  await edit.getByRole("checkbox", { name: "Edit Draft 1" }).check();
  await edit.getByRole("checkbox", { name: "Edit Draft 2" }).check();
  const bar = edit.getByTestId("batch-bar");
  await expect(bar).toContainText("2 picked");
  await bar.getByRole("textbox", { name: "Edit instruction" }).fill("add the Viola logo on the jacket's left chest");
  await bar.getByRole("button", { name: "Get quote" }).click();

  const dialog = page.getByTestId("quote-dialog");
  await expect(dialog).toBeVisible();
  const total = `$${(2 * PRICE).toFixed(2)}`;
  await expect(dialog.getByTestId("quote-total")).toHaveText(total);
  // nothing has run yet: both items wait for the yes
  await expect(edit.getByTestId("batch-item")).toHaveCount(2);
  await dialog.getByRole("button", { name: `Run for ${total}` }).click();
  await expect(dialog).toBeHidden();

  const result = edit.getByTestId("batch-result");
  await expect(result).toContainText("2 of 2 done", { timeout: 30_000 });
  await expect(result.getByTestId("before-after")).toHaveCount(2);
  await expect(result.getByRole("img", { name: /^Before: Draft 1/ })).toBeVisible();
  await expect(result.getByRole("img", { name: /^After: edit/ }).first()).toBeVisible();
  // the originals are kept; the edits are new keyframes beside them
  await expect(edit.getByRole("checkbox")).toHaveCount(4);

  // ---- salvage: retrim take A of a pair ------------------------------------------------------------
  await readyPair(req, shotId);
  await page.getByRole("navigation", { name: "Shot views" }).getByRole("link", { name: "Takes" }).click();
  const view = page.getByTestId("takes-view");
  const strip = view.getByTestId("takes-strip");
  await strip.getByRole("listitem", { name: /A.*, ready/ }).first().click();
  await view.getByRole("button", { name: "Salvage…" }).click();
  const drawer = view.getByTestId("salvage");
  // the ladder in order, cheapest first
  await expect(drawer.locator("[data-op]").first()).toHaveAttribute("data-op", "retrim");
  await expect(drawer.getByTestId("rung-flip").getByRole("list", { name: /blocked$/ })).toHaveCount(0);
  const retrim = drawer.getByTestId("rung-retrim");
  await retrim.getByLabel("Retrim from").fill("0.25");
  await retrim.getByLabel("Retrim to").fill("0.75");
  await retrim.getByRole("button", { name: "Retrim" }).click();
  const made = strip.getByRole("listitem", { name: /\(retrim\).*, ready/ });
  await expect(made).toBeVisible({ timeout: 30_000 });
  await expect(view.getByTestId("take-count")).toHaveText("3 takes");
  await made.click();
  await expect(view.getByTestId("take-lineage")).toContainText("retrim");

  // ---- flip is blocked on a shot marked with on-screen text ---------------------------------------
  await patchShot(req, shotId, { has_text: true });
  await page.reload();
  await strip.getByRole("listitem", { name: /A.*, ready/ }).first().click();
  await view.getByRole("button", { name: "Salvage…" }).click();
  const flip = view.getByTestId("salvage").getByTestId("rung-flip");
  await expect(flip.getByRole("list", { name: "Flip blocked" })).toContainText("text would read backwards");
  await expect(flip.getByRole("button", { name: "Flip" })).toBeDisabled();

  // ---- region edit: shown with its reason until the project has a model that can do it -------------
  await view.getByRole("button", { name: "Region edit…" }).click();
  const region = view.getByTestId("region-edit");
  await expect(region.getByTestId("region-unavailable")).toBeVisible();
  await view.getByRole("button", { name: "Region edit…" }).click();
  await setModel(req, projectId, "video_region_edit", "mock:video-region", { mock_price_usd: PRICE });
  await view.getByRole("button", { name: "Region edit…" }).click();
  await expect(region).toContainText("With mock:video-region. The original take is kept.");
  await expect(region.getByTestId("region-unavailable")).toHaveCount(0);
});
