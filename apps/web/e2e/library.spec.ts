// SPDX-License-Identifier: AGPL-3.0-or-later
import { expect, test } from "@playwright/test";
import { client, createProject, png, signIn, signup, type Account } from "./prepro-helpers";

// 8.3 Library and lock panel (preproduction-and-references): add a character to a project's library,
// give it a state, make lock v1, upload an image for each of the five tests, pass them all: the lock holds.

test.describe.configure({ mode: "serial", timeout: 120_000 });

const TESTS = ["Front close-up", "Three-quarter medium", "Profile", "Full figure in motion", "Wide with a small face"];

let acct: Account;
let pid = "";

test.beforeAll(async ({ request }) => {
  acct = await signup(request, "library");
  pid = await createProject(client(request, acct), "The Lamp");
});

test("8.3 library: a state, five test images, all pass, the lock is held", async ({ page }, info) => {
  await signIn(page, acct.email);
  await page.goto(`/p/${pid}/library`);
  const lib = page.getByTestId("library-page");
  await expect(lib.getByRole("heading", { name: "Library" })).toBeVisible();
  await expect(lib.getByText("The library is empty.")).toBeVisible();

  // add Mom to this project's library
  const add = page.getByRole("form", { name: "Add to the library" });
  await add.getByLabel("Add a").selectOption("character");
  await add.getByLabel("Name").fill("Mom");
  await add.getByRole("button", { name: "Add to this project" }).click();
  await lib.locator('[data-asset="Mom"]').click();

  const ap = page.getByTestId("asset-page");
  await expect(ap.getByRole("heading", { name: "Mom" })).toBeVisible();

  // a state: Mom (wet), linked to its base
  await ap.getByLabel("New state").fill("wet");
  await ap.getByRole("button", { name: "Add state" }).click();
  await expect(ap.getByRole("list", { name: "States" }).getByRole("link", { name: "Mom (wet)" })).toBeVisible();

  // lock v1 with a written descriptor (no approved card to start from)
  const lock = ap.getByTestId("lock-panel");
  await lock.getByLabel("Descriptor").fill("Woman, 40s, soot-grey headscarf, deep-set eyes, chapped hands, brown wool coat.");
  await lock.getByRole("button", { name: "Make lock v1" }).click();
  await expect(lock.getByTestId("lock-state")).toHaveText("testing");
  await expect(lock.getByTestId("descriptor")).toContainText("soot-grey headscarf");
  await expect(lock.locator("[data-test]")).toHaveCount(5);

  for (const [i, purpose] of TESTS.entries()) {
    const slot = lock.locator(`[data-test="${purpose}"]`);
    await slot.getByLabel(`Image for ${purpose}`).setInputFiles({ name: `test-${i + 1}.png`, mimeType: "image/png", buffer: png(i + 1) });
    await expect(slot.getByTestId("verdict")).toHaveText("waiting for a verdict");
    await expect(slot.locator("img")).toBeVisible();
    await slot.getByRole("button", { name: `Pass ${purpose}` }).click();
    await expect(slot.getByTestId("verdict")).toHaveText("pass");
    if (i < TESTS.length - 1) await expect(lock.getByTestId("lock-state")).toHaveText("testing");
  }
  await expect(lock.getByTestId("lock-state")).toHaveText("held");

  // held after a reload, and the asset's held lock reads the descriptor word for word
  await page.reload();
  await expect(page.getByTestId("lock-panel").getByTestId("lock-state")).toHaveText("held");
  await page.getByTestId("lock-panel").scrollIntoViewIfNeeded();
  await page.screenshot({ path: info.outputPath("lock-held.png") });
  const c = client(page.request, acct);
  const assets = (await c.get(`/library/assets?project_id=${pid}&q=mom`)) as { id: string; state: string | null }[];
  const mom = assets.find((a) => a.state === null)!;
  const held = await c.get(`/library/assets/${mom.id}/lock`);
  expect(held.state).toBe("held");
  expect(held.descriptor).toContain("chapped hands");
});
