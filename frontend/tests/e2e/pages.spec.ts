import { expect, test } from "@playwright/test";
import { join } from "node:path";

const shots = process.env.SCREENSHOT_DIR || "test-results";

const PAGES: [string, string][] = [
  ["/", "Overview"],
  ["/operations", "Dashboard"],
  ["/jobs", "Live job feed"],
  ["/candidates", "Candidates"],
  ["/profile", "Profile & CV"],
  ["/assignments", "Assignments"],
  ["/applications", "Applications"],
  ["/team", "Team members"],
  ["/reviews", "Quality reviews"],
  ["/interviews", "Interviews"],
  ["/workspace", "My workspace"],
  ["/resumes", "Tailored resumes"],
  ["/watchlist", "Employer watchlist"],
  ["/notifications", "Notifications"],
  ["/analytics", "Analytics"],
  ["/analytics/candidate", "Analytics"],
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
  const card = page.getByTestId("kanban").getByRole("button", { name: /Senior Applied AI Engineer/ });
  await expect(card).toBeVisible();
  await card.click();
  await expect(page.getByLabel("Application details").getByText("Shortlisted").first()).toBeVisible();
});

test("uploading a CV fills in the profile", async ({ page, request }) => {
  expect((await request.post("/api/demo/seed", { data: {} })).ok()).toBeTruthy();
  await page.goto("/profile");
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

test("a CV stored before automatic filling can fill the profile in one click", async ({ page, request }) => {
  const cand = await (await request.post("/api/candidates", { data: { label: "Legacy" } })).json();
  const cv = "Sam Legacy\nBackend Engineer\n\nExperience\nBackend Engineer, Acme   2019 - Present\n- Built Go services with gRPC and PostgreSQL\n\nSkills\nGo, gRPC, PostgreSQL, Docker, Kubernetes\n";
  const up = await request.post(`/api/candidates/${cand.id}/documents?fill_profile=false`, {
    multipart: { file: { name: "legacy.txt", mimeType: "text/plain", buffer: Buffer.from(cv) } },
  });
  expect(up.ok()).toBeTruthy();
  // Select the new profile before the app starts, so its own default selection can't race this test.
  await page.addInitScript((id) => localStorage.setItem("jobradar.candidateId", String(id)), cand.id);
  await page.goto("/profile");
  await expect(page.getByRole("heading", { level: 2, name: "Legacy" })).toBeVisible();
  await expect(page.getByText("Profile readiness")).toBeVisible();
  await page.getByRole("button", { name: "Fill my profile from it" }).click();
  await expect(page.getByText("Profile filled from your CV:")).toBeVisible();
  await expect(page.getByText("Acme")).toBeVisible();
  await expect(page.getByRole("button", { name: "Fill my profile from it" })).toHaveCount(0);
});

test("reviewing jobs one after another from the feed", async ({ page, request }) => {
  const seeded = await (await request.post("/api/demo/seed", { data: {} })).json();
  await page.addInitScript((id) => localStorage.setItem("jobradar.candidateId", String(id)), seeded.candidate_id);
  await page.goto("/operations");
  await expect(page.getByText("Your next actions")).toBeVisible();
  await page.goto("/jobs?sort=published");
  const cards = page.getByTestId("job-card");
  await expect(cards.first()).toBeVisible();
  const second = await cards.nth(1).locator("a").first().innerText();
  await cards.first().locator("a").first().click();
  const bar = page.getByTestId("review-bar");
  await expect(bar).toContainText("Job 1 of");
  await page.keyboard.press("j");
  await expect(page.getByRole("heading", { level: 1, name: second })).toBeVisible();
  await expect(bar).toContainText("Job 2 of");
  await bar.getByRole("button", { name: "Not interested" }).click();
  await expect(bar).toContainText("Job 3 of");
});
