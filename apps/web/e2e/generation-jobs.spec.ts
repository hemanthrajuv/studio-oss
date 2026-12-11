// SPDX-License-Identifier: AGPL-3.0-or-later
import { expect, test } from "@playwright/test";
import { makeShot, newProject, openGateD, setModel, signUp, startDrafts } from "./gen-helpers";

// generation-core 10.3: the job monitor, live over SSE, with the mock provider (free, no network).
// Needs the API behind /api in dev (the mock provider listed) and a worker serving the gen pool.

const stamp = `${Date.now()}-${Math.floor(Math.random() * 1e6)}`;
const FAILURE = `mock GPU out of memory ${stamp}`;

test("10.3 a mock job reaches succeeded live; a failed one shows its own error and can be retried", async ({ page }) => {
  test.setTimeout(120_000);
  await signUp(page, "Ola Queue", `gcweb-jobs-${stamp}@studio.test`);
  const projectId = await newProject(page, `Queue ${stamp}`);
  const req = page.request;
  await openGateD(req, projectId);
  const shotId = await makeShot(req, projectId, "2B");
  await setModel(req, projectId, "keyframe_draft", "mock:image");

  // open the monitor from the project rail; it is empty and connected
  await page.getByRole("link", { name: "Jobs", exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`/p/${projectId}/jobs$`));
  await expect(page.getByText(/No jobs yet/)).toBeVisible();

  // a job started elsewhere appears and reaches succeeded with no reload
  await startDrafts(req, shotId, 1);
  const jobs = page.getByTestId("jobs");
  // generation rows only: a draft that lands also queues its automatic check (review.judge) in the same list
  const runs = jobs.locator('tr[data-job][data-kind="gen.run"]');
  const ok = runs.first();
  await expect(ok).toBeVisible({ timeout: 15_000 });
  await expect(ok).toContainText("Shot 2B · draft 1");
  await expect(ok).toHaveAttribute("data-state", "succeeded", { timeout: 60_000 });
  await expect(ok).toContainText("mock:image");
  // the draft's check runs on the fake judge and passes; it is not a failed job
  await expect(jobs.locator('tr[data-job][data-kind="review.judge"]').first()).toHaveAttribute("data-state", "succeeded", { timeout: 60_000 });
  // the project's event stream delivered the change (not only the fallback refresh)
  await expect(page.getByTestId("live")).toHaveAttribute("data-live", "live");

  // a failing mock run: the row shows failed and the provider's error, word for word
  await setModel(req, projectId, "keyframe_draft", "mock:image", { mock_fail: FAILURE });
  await startDrafts(req, shotId, 1);
  const failed = runs.and(jobs.locator('[data-state="failed"]')).first();
  await expect(failed).toBeVisible({ timeout: 60_000 });
  await failed.getByRole("button", { name: "Error" }).click();
  await expect(page.getByTestId("job-error")).toContainText(FAILURE);

  // filters narrow the list
  await page.getByRole("group", { name: "Filter by state" }).getByRole("button", { name: "Succeeded" }).click();
  await expect(runs).toHaveCount(1);
  await expect(runs.first()).toHaveAttribute("data-state", "succeeded");
  await page.getByRole("group", { name: "Filter by state" }).getByRole("button", { name: "All" }).click();
  await expect(runs).toHaveCount(2);

  // retry the failed one: free, so it starts at once and shows as a retry
  await runs.and(jobs.locator('[data-state="failed"]')).first().getByRole("button", { name: "Retry" }).click();
  await expect(page.getByText("Retried.")).toBeVisible();
  await expect(runs).toHaveCount(3, { timeout: 15_000 });
  const retry = runs.filter({ hasText: "a retry" });
  await expect(retry).toHaveCount(1);
  // the retry keeps the original request, so the mock fails it again with the same words
  await expect(retry).toHaveAttribute("data-state", "failed", { timeout: 60_000 });
  await page.screenshot({ path: "../../recordings/qa/gcweb/job-monitor.png", fullPage: true });
});
