import { expect, test } from "@playwright/test";
import { join } from "node:path";

const shots = process.env.SCREENSHOT_DIR || "test-results";

const PAGES: [string, string][] = [
  ["/", "Dashboard"],
  ["/jobs", "Live job feed"],
  ["/applications", "Applications"],
  ["/resumes", "Tailored resumes"],
  ["/candidates", "Profile & CV"],
  ["/watchlist", "Employer watchlist"],
  ["/notifications", "Notifications"],
  ["/analytics", "Analytics"],
  ["/settings", "Settings and source health"],
];

test("every page renders against the real API without errors", async ({ page, request }) => {
  expect((await request.post("/api/demo/seed", { data: {} })).ok()).toBeTruthy();
  const consoleErrors: string[] = [];
  page.on("console", (m) => m.type() === "error" && consoleErrors.push(m.text()));
  page.on("pageerror", (e) => consoleErrors.push(e.message));

  for (const [path, heading] of PAGES) {
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
    await expect(page.getByText("Loading…")).toHaveCount(0);
    await expect(page.getByText("Could not load this section")).toHaveCount(0);
  }
  await page.goto("/watchlist");
  await expect(page.getByText("Northwind Analytics (Demo)")).toBeVisible();
  await page.screenshot({ path: join(shots, "watchlist.png"), fullPage: true });
  expect(consoleErrors).toEqual([]);
});

test("tailoring a resume and tracking an application", async ({ page, request }) => {
  expect((await request.post("/api/demo/seed", { data: {} })).ok()).toBeTruthy();
  await page.goto("/jobs");
  await page.getByRole("link", { name: "Senior Applied AI Engineer" }).click();
  await page.getByRole("button", { name: "Tailor resume" }).click();
  await expect(page.getByText("Tailored for this job")).toBeVisible();
  await expect(page.getByText(/Draft: exports are watermarked/)).toBeVisible();
  await page.getByRole("button", { name: "Approve for use" }).click();
  await expect(page.getByText("Approved").first()).toBeVisible();
  await page.screenshot({ path: join(shots, "tailored.png"), fullPage: true });

  await page.goto("/jobs");
  await page.getByRole("link", { name: "Senior Applied AI Engineer" }).click();
  await page.getByRole("button", { name: "Shortlist & track" }).click();
  await expect(page.getByText(/Tracked:/)).toBeVisible();
  await page.goto("/applications");
  await page.getByRole("button", { name: /Senior Applied AI Engineer/ }).click();
  await page.getByLabel("Status").selectOption("applied");
  await expect(page.getByText(/Shortlisted → Applied/)).toBeVisible();
});

test("uploading a CV fills in the profile", async ({ page, request }) => {
  expect((await request.post("/api/demo/seed", { data: {} })).ok()).toBeTruthy();
  await page.goto("/candidates");
  const cv = [
    "Riley Example",
    "Staff Platform Engineer",
    "riley@example.com",
    "",
    "Experience",
    "Staff Platform Engineer, Orbit Systems   Mar 2020 - Present",
    "- Ran Terraform and Kubernetes for 40 services on AWS",
    "",
    "Skills",
    "Terraform, Kubernetes, AWS, Go",
  ].join("\n");
  await page.getByTestId("cv-input").setInputFiles({ name: "riley.txt", mimeType: "text/plain", buffer: Buffer.from(cv) });
  await expect(page.getByText("Profile filled from your CV:")).toBeVisible();
  await expect(page.getByText(/\d+ jobs scored/)).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("Orbit Systems")).toBeVisible();
  await expect(page.getByRole("button", { name: "Delete Terraform" })).toBeVisible();
  await expect(page.getByText("riley.txt")).toBeVisible();
  await page.screenshot({ path: join(shots, "cv-filled.png"), fullPage: true });
});
