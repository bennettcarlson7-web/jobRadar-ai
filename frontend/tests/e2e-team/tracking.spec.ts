import { expect, test, type Browser, type Page } from "@playwright/test";
import { join } from "node:path";

const shots = process.env.SCREENSHOT_DIR || "test-results";
const MANAGER = { email: "track-manager@example.com", password: "manager-password-1" };
const BIDDER = { email: "track-bidder@example.com", password: "bidder-password-12" };

// Click a main-menu entry (pages may also link to the same place in their own content).
const menu = (page: Page, name: string) => page.getByRole("navigation", { name: "Main" }).getByRole("link", { name });

async function signIn(browser: Browser, who: { email: string; password: string }): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  await page.goto("/");
  await page.getByLabel("Email").fill(who.email);
  await page.getByLabel("Password").fill(who.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByTestId("org-role")).toBeVisible();
  return page;
}

test("live tracker: email events update the dashboard, timeline and action center without a reload", async ({ browser, request }) => {
  expect((await request.post("/api/auth/register", { data: MANAGER })).status()).toBe(201);
  expect((await request.post("/api/auth/login", { data: MANAGER })).ok()).toBeTruthy();
  const seed = await (await request.post("/api/demo/seed", { data: {} })).json();
  const cid = seed.candidate_id as number;
  const bidder = await (await request.post("/api/team/members", { data: { ...BIDDER, role: "bidder", display_name: "Tia Tracker" } })).json();
  await request.put(`/api/team/candidates/${cid}/bidders`, { data: { user_ids: [bidder.user_id] } });
  // An application submitted outside JobRadar, with explicit confirmation.
  const ext = await request.post("/api/work/applications/external", { data: {
    candidate_id: cid, company_name: "Acme Robotics", job_title: "Senior Backend Engineer",
    application_url: "https://jobs.acmerobotics.example/123",
    submitted: { confirmed: true, method: "employer_site", reference: "R-4471" },
  } });
  expect(ext.status()).toBe(201);
  const appId = (await ext.json()).id as number;

  const mgr = await signIn(browser, MANAGER);
  await menu(mgr, "Live tracker").click();
  await expect(mgr.getByRole("heading", { level: 1, name: "Live application tracker" })).toBeVisible();
  await expect(mgr.getByTestId("trk-submitted_today")).toHaveText("1");
  await expect(mgr.getByTestId("tracked-row")).toHaveCount(1);

  // A recruiter email arrives (added by hand here; a connected mailbox uses the same pipeline).
  const email = await request.post(`/api/tracking/candidates/${cid}/emails`, { data: {
    from_address: "jane@acmerobotics.example", from_name: "Jane Roe", subject: "Interview: Senior Backend Engineer",
    body: "Hi, thanks for applying (ref R-4471). We would like to invite you to an interview. Please share your availability.",
  } });
  expect((await email.json()).effect).toBe("applied");
  // The open dashboard picks it up on its own.
  await expect(mgr.getByTestId("live-feed").getByText("Interview invitation").first()).toBeVisible({ timeout: 30_000 });
  await expect(mgr.getByTestId("tracked-row").first()).toContainText("Interview scheduled", { timeout: 30_000 });
  await mgr.screenshot({ path: join(shots, "tracking-dashboard.png"), fullPage: true });

  // Timeline with source, evidence and status change.
  await mgr.getByTestId("tracked-row").first().click();
  const tl = mgr.getByTestId("application-timeline");
  await expect(tl.getByTestId("timeline-event").filter({ hasText: "Interview invitation" })).toContainText("Email");
  await expect(tl.getByTestId("timeline-event").filter({ hasText: "Interview invitation" })).toContainText("Submitted → Interview scheduled");
  await mgr.screenshot({ path: join(shots, "tracking-timeline.png"), fullPage: true });
  await mgr.keyboard.press("Escape");
  await mgr.goto("/tracking");

  // An unmatched confirmation needs a person: it never creates an application by itself.
  await request.post(`/api/tracking/candidates/${cid}/emails`, { data: {
    from_address: "no-reply@lever.co", from_name: "Globex", subject: "Thank you for applying to Globex",
    body: "Thank you for applying to Globex. We have received your application for the Data Engineer position.",
  } });
  await menu(mgr, "Action center").click();
  const card = mgr.getByTestId("review-card").first();
  await expect(card).toContainText("external confirmation");
  const review = mgr.getByTestId("review-item").first();
  await expect(review.getByRole("button", { name: "Record application" })).toBeDisabled();
  await review.getByLabel("Job title").fill("Data Engineer");
  await review.getByRole("checkbox").check();
  await review.getByRole("button", { name: "Record application" }).click();
  await expect(mgr.getByText("Nothing to decide")).toBeVisible();
  // The availability request became a task with a grounded draft that is never sent automatically.
  await mgr.getByLabel("Whose tasks").selectOption("all");
  const task = mgr.getByTestId("task").filter({ hasText: "Send availability" });
  await expect(task).toBeVisible();
  await task.getByRole("button", { name: "Suggested reply" }).click();
  await expect(mgr.getByText("JobRadar never sends email")).toBeVisible();
  await mgr.screenshot({ path: join(shots, "tracking-actions.png"), fullPage: true });
  await mgr.getByRole("button", { name: "Close" }).last().click();

  // Candidate detail: only this candidate's applications, mailbox consent stays with the candidate.
  await mgr.goto(`/candidates/${cid}/tracking`);
  await expect(mgr.getByTestId("candidate-metrics")).toContainText("Confirmed applications");
  await expect(mgr.getByTestId("tracked-row")).toHaveCount(2);
  await expect(mgr.getByText("Only the candidate can connect their own mailbox")).toBeVisible();
  await mgr.screenshot({ path: join(shots, "tracking-candidate.png"), fullPage: true });

  // The bidder sees the same application timeline and their action items.
  const bid = await signIn(browser, BIDDER);
  await menu(bid, "Action center").click();
  await expect(bid.getByTestId("task").filter({ hasText: "Send availability" })).toBeVisible();
  expect((await bid.request.get(`/api/tracking/applications/${appId}`)).ok()).toBeTruthy();
});
