import { defineConfig, devices } from "@playwright/test";

// Runs against the real FastAPI backend serving the production build (npm run build first).
export default defineConfig({
  testDir: "tests/e2e",
  timeout: 60_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: "http://127.0.0.1:8010",
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], viewport: { width: 1280, height: 900 } } }],
  webServer: {
    command: "node tests/e2e/start-backend.mjs",
    url: "http://127.0.0.1:8010/api/health",
    reuseExistingServer: false,
    timeout: 120_000,
    stdout: "pipe",
  },
});
