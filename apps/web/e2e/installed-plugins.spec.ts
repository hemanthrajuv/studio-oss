// SPDX-License-Identifier: AGPL-3.0-or-later
import { expect, test } from "@playwright/test";
import { signUp } from "./gen-helpers";
import { join } from "./review-helpers";

// open-source-release 7.5: Settings → Installed plugins, for owners. Needs the API (and its venv) with two plugins
// installed, as a self-hoster would install them (`uv pip install --no-deps <dir>` into the API's environment,
// then restart): plugins/template-provider, which loads, and e2e/fixtures/plugins/studio-provider-oldsdk, which
// declares SDK >=2,<3 and so is skipped with the reason.

const stamp = Date.now();
const mail = (who: string) => `${who}-plugins-${stamp}@example.com`;

test("7.5 an owner sees the template plugin with its licence and a skipped plugin with its reason; others see nothing", async ({ page, browser, baseURL }) => {
  test.setTimeout(120_000);
  await signUp(page, "Opal Owner", mail("owner"));
  await page.goto("/settings");
  const sec = page.getByTestId("installed-plugins");
  await expect(sec).toContainText("Installed plugins");
  await expect(sec).toContainText(/SDK 1\.\d+\.\d+ · 2 installed, 1 skipped/);

  // the template plugin: loaded, its own licence, version, capability and the model's licence
  const tpl = sec.locator('tr[data-plugin="template"]');
  await expect(tpl, "install plugins/template-provider into the test API (see the comment above)").toHaveAttribute("data-state", "loaded");
  await expect(tpl.getByTestId("licence")).toHaveText("MIT-0");
  await expect(tpl).toContainText("0.1.0");
  await expect(tpl).toContainText("image");
  await expect(tpl).toContainText("SDK >=1,<2");
  await expect(tpl.getByTestId("model-licences")).toContainText("template:image: Vendor terms of service");

  // the skipped plugin and why
  const old = sec.locator('tr[data-plugin="oldsdk"]');
  await expect(old).toHaveAttribute("data-state", "skipped");
  await expect(old).toContainText("skipped");
  await expect(old.getByTestId("skip-reason")).toHaveText(/needs SDK >=2,<3, but this Studio ships SDK 1\.\d+\.\d+/);

  // built-in providers are listed as part of Studio
  const mock = sec.locator('tr[data-plugin="mock"]');
  await expect(mock).toContainText("built in");
  await expect(mock.getByTestId("licence")).toContainText("AGPL-3.0-or-later");
  await sec.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "../../recordings/lsweb-playwright/installed-plugins.png", fullPage: true });

  // a producer and a client in the same workspace: no section, and the API refuses them
  for (const [role, name] of [["producer", "Pia Producer"], ["client", "Cal Client"]]) {
    const who = await join(page, browser, baseURL, role, name, mail(role));
    await who.page.goto("/settings");
    await expect(who.page.getByRole("heading", { name: "Settings", exact: true })).toBeVisible();
    await expect(who.page.getByTestId("installed-plugins")).toHaveCount(0);
    expect((await who.page.request.get("/api/admin/plugins")).status(), role).toBe(403);
    await who.ctx.close();
  }

  // signed out: sent to sign in; the API answers 401
  const anon = await browser.newContext({ baseURL });
  const ap = await anon.newPage();
  await ap.goto("/settings");
  await expect(ap).toHaveURL(/\/signin/);
  expect((await ap.request.get("/api/admin/plugins")).status()).toBe(401);
  await anon.close();
});
