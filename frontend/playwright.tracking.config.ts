import { defineConfig, devices } from "@playwright/test";

// Live application tracking flows: their own backend (fresh database) on a separate port.
export default defineConfig({
  testDir: "tests/e2e-team",
  testMatch: "tracking.spec.ts",
  timeout: 90_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  use: { baseURL: "http://127.0.0.1:8012", trace: "retain-on-failure" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], viewport: { width: 1400, height: 950 } } }],
  webServer: {
    command: "node tests/e2e/start-backend.mjs",
    env: { E2E_PORT: "8012", E2E_AUTH_MODE: "password" },
    url: "http://127.0.0.1:8012/api/health",
    reuseExistingServer: false,
    timeout: 120_000,
    stdout: "pipe",
  },
});
