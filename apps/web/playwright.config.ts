// SPDX-License-Identifier: AGPL-3.0-or-later
import { defineConfig, devices } from "@playwright/test";

// E2E runs against a production build of the web app. The API must be reachable at
// STUDIO_API_URL (default http://127.0.0.1:8000) for the flows under e2e/flows; the
// /dev/components check needs only the web app.
// Set E2E_BASE_URL to test an already running stack (e.g. the compose deployment).
const port = Number(process.env.E2E_PORT || 3100);
const external = process.env.E2E_BASE_URL;

// Videos, traces and screenshots go to the repo's gitignored recordings/ folder, never into git.
export default defineConfig({
  testDir: "./e2e",
  outputDir: "../../recordings/playwright",
  timeout: 60_000,
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: external || `http://localhost:${port}`,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    video: "on",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: external
    ? undefined
    : {
        command: `pnpm build && pnpm exec next start -p ${port}`,
        url: `http://localhost:${port}/dev/components`,
        reuseExistingServer: !process.env.CI,
        timeout: 240_000,
      },
});
