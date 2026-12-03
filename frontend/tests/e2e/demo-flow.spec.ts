import { expect, test } from "@playwright/test";
import { join } from "node:path";

const shots = process.env.SCREENSHOT_DIR || "test-results";

test("demo data flows from collection to dashboard, feed, detail and live updates", async ({ page, request }) => {
  const seed = await request.post("/api/demo/seed", { data: {} });
  expect(seed.ok()).toBeTruthy();

  // Dashboard: stat tiles render real numbers (collection ran today, so 0 is a real zero, not missing data).
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();
  await page.getByRole("link", { name: "Daily operations" }).click();
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
  await expect(page.getByTestId("metric-Newly discovered (24h)")).toHaveText("0");
  await expect(page.getByText("Open jobs by eligibility")).toBeVisible();
  await expect(page.getByText("No new matching jobs in the last 24 hours")).toBeVisible();

  // Feed: baseline demo jobs are shown and labelled as synthetic.
  await page.getByRole("link", { name: "Live opportunities" }).click();
  await expect(page.getByTestId("job-card").first()).toBeVisible();
  await expect(page.getByText("Synthetic demo").first()).toBeVisible();
  await expect(page.getByText("Senior Applied AI Engineer")).toBeVisible();
  await page.screenshot({ path: join(shots, "feed.png"), fullPage: true });

  // Job detail with match analysis.
  await page.getByRole("link", { name: "Senior Applied AI Engineer" }).click();
  await expect(page.getByText("Why this score")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Eligibility" })).toBeVisible();
  await expect(page.getByText("Synthetic demo posting generated for testing")).toBeVisible();
  await page.screenshot({ path: join(shots, "job-detail.png"), fullPage: true });

  // A new posting appears on the open feed through Server-Sent Events, without reloading.
  await page.getByRole("link", { name: "Live opportunities" }).click();
  await expect(page.getByTestId("job-card").first()).toBeVisible();
  const sim = await request.post("/api/demo/simulate", { data: { action: "new" } });
  expect(sim.ok()).toBeTruthy();
  const title = (await sim.json()).title as string;
  const card = page.getByTestId("job-card").filter({ hasText: title });
  await expect(card).toBeVisible({ timeout: 20_000 });
  await expect(card.getByText("New", { exact: true })).toBeVisible();

  // The dashboard now counts it and shows it among live opportunities.
  await page.getByRole("link", { name: "Daily operations" }).click();
  await expect(page.getByTestId("metric-Newly discovered (24h)")).toHaveText("1");
  await expect(page.getByTestId("job-card").filter({ hasText: title })).toBeVisible();
  await page.screenshot({ path: join(shots, "dashboard.png"), fullPage: true });

  // The new high-priority job produced exactly one in-app alert.
  await page.getByRole("link", { name: /Notifications/ }).click();
  await expect(page.getByRole("link", { name: title })).toHaveCount(1);
});
