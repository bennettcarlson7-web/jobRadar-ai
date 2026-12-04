import { expect, test, type APIRequestContext, type Browser, type Page } from "@playwright/test";
import { join } from "node:path";

const shots = process.env.SCREENSHOT_DIR || "test-results";
const MANAGER = { email: "manager@example.com", password: "manager-password-1" };
const BIDDER = { email: "bidder@example.com", password: "bidder-password-12" };
const REVIEWER = { email: "reviewer@example.com", password: "reviewer-password-1" };

async function signIn(browser: Browser, who: { email: string; password: string }): Promise<Page> {
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  await page.goto("/");
  await page.getByLabel("Email").fill(who.email);
  await page.getByLabel("Password").fill(who.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByTestId("org-role")).toBeVisible();
  return page;
}

async function setUpTeam(request: APIRequestContext): Promise<{ candidateId: number }> {
  expect((await request.post("/api/auth/register", { data: MANAGER })).status()).toBe(201);
  expect((await request.post("/api/auth/login", { data: MANAGER })).ok()).toBeTruthy();
  const seed = await (await request.post("/api/demo/seed", { data: {} })).json();
  const bidder = await (await request.post("/api/team/members", { data: { ...BIDDER, role: "bidder", display_name: "Bea Bidder" } })).json();
  await request.post("/api/team/members", { data: { ...REVIEWER, role: "reviewer", display_name: "Rae Reviewer" } });
  await request.put(`/api/team/candidates/${seed.candidate_id}/bidders`, { data: { user_ids: [bidder.user_id] } });
  await request.put("/api/team/policy", { data: { auto_assign: false, pool_min_priority: "low" } });
  const pool = await (await request.post("/api/work/assignments/refresh")).json();
  expect(pool.pooled).toBeGreaterThan(0);
  return { candidateId: seed.candidate_id };
}

test("manager, bidder and reviewer work one application end to end", async ({ browser, request }) => {
  await setUpTeam(request);

  // Manager: command center, team, pool.
  const mgr = await signIn(browser, MANAGER);
  await expect(mgr.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();
  await expect(mgr.getByTestId("kpi-active_bidders")).toHaveText("1");
  await expect(mgr.getByRole("cell", { name: "Bea Bidder" })).toBeVisible();
  await mgr.screenshot({ path: join(shots, "team-overview.png"), fullPage: true });
  await mgr.getByRole("link", { name: "Team members" }).click();
  await expect(mgr.getByTestId("member-row")).toHaveCount(3);
  await mgr.getByRole("link", { name: "Assignments" }).click();
  await expect(mgr.getByTestId("assignment-row").first()).toBeVisible();
  await mgr.screenshot({ path: join(shots, "team-assignments.png"), fullPage: true });

  // Bidder: sees only their workspace navigation, claims, starts and prepares.
  const bid = await signIn(browser, BIDDER);
  await expect(bid.getByRole("heading", { level: 1, name: "My workspace" })).toBeVisible();
  await expect(bid.getByRole("link", { name: "Team members" })).toHaveCount(0);
  await expect(bid.getByRole("link", { name: "Employer watchlist" })).toHaveCount(0);
  const panel = bid.getByTestId("assignment-panel");
  await panel.getByRole("button", { name: "Claim" }).click();
  await panel.getByRole("button", { name: "Start work" }).click();
  await expect(panel.getByText("Preparing").first()).toBeVisible();
  await panel.getByRole("button", { name: "Generate resume + cover letter" }).click();
  const resume = bid.getByTestId("material-tailored_resume");
  await expect(resume).toBeVisible();
  await expect(resume.getByText("AI/rule draft · not approved")).toBeVisible();
  await resume.locator("summary").click();
  await expect(resume.getByRole("button", { name: "Approve" })).toHaveCount(0); // bidders cannot approve drafts
  await resume.getByRole("button", { name: "Use for this application" }).click();
  await expect(resume.getByText("attached")).toBeVisible();
  await bid.screenshot({ path: join(shots, "team-workspace.png"), fullPage: true });

  // Reviewer approves the draft (bidders can't), then the bidder sends it for review.
  const rev = await signIn(browser, REVIEWER);
  await rev.goto(bid.url());
  await rev.goto("/applications?view=table");
  await expect(rev.getByRole("heading", { level: 1, name: "Applications" })).toBeVisible();
  const mats = await (await rev.request.get("/api/work/applications")).json();
  const appRow = mats.items[0];
  expect(appRow.material_id).toBeTruthy();
  expect((await rev.request.post(`/api/materials/${appRow.material_id}/approve`)).ok()).toBeTruthy();

  await bid.reload();
  await panel.getByRole("button", { name: /Mark ready/ }).click();
  await expect(panel.getByText("Review required")).toBeVisible();

  await rev.goto("/reviews");
  await expect(rev.getByTestId("review-item")).toHaveCount(1);
  await expect(rev.getByText(/first 5 applications/)).toBeVisible();
  await rev.getByLabel("Comments").fill("Accurate and tailored.");
  await rev.getByRole("button", { name: "Approve", exact: true }).click();
  await expect(rev.getByText("Nothing to review")).toBeVisible();

  // Bidder records the confirmed submission.
  await bid.reload();
  await panel.getByRole("button", { name: "Record submission…" }).click();
  const dialog = bid.getByRole("dialog", { name: "Record the submission" });
  await expect(dialog.getByRole("button", { name: "Record submission" })).toBeDisabled();
  await dialog.getByLabel("Confirmation reference").fill("CONF-42");
  await dialog.getByRole("checkbox").check();
  await dialog.getByRole("button", { name: "Record submission" }).click();
  await expect(panel.getByText("Submitted via employer site")).toBeVisible();

  // Manager sees it on the board with its history.
  await mgr.goto("/applications");
  const applied = mgr.getByTestId("kanban").locator("div", { hasText: /^Submitted \(1\)/ });
  await expect(applied.first()).toBeVisible();
  await mgr.getByTestId("kanban").getByRole("button", { name: /Senior|Engineer|Developer/ }).first().click();
  await expect(mgr.getByText("CONF-42")).toBeVisible();
  await expect(mgr.getByText(/Confirmed by Bea Bidder/)).toBeVisible();
  await mgr.screenshot({ path: join(shots, "team-applications.png"), fullPage: true });
});
