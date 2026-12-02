# JobRadar AI — User Guide

JobRadar AI watches the job boards of companies you choose and spots roles as soon as they are published. It checks each role against your profile and alerts you to the ones worth applying for. It can also tailor your resume to a role, using only facts you have approved.

It **never applies or contacts employers for you**. You always apply yourself, on the employer's official page.

**No setup needed to browse:** JobRadar starts with 28 well-known employers, such as Stripe, Airbnb, Spotify and Notion, and checks them automatically. The Dashboard and Live job feed list their newest jobs right away, with no profile or resume. Only **remote jobs open to the US** are kept: a role is included when its location names the US (or North America) or it is remote with no country limit. Everything else is skipped and never stored. You can remove any of these employers or add your own in the Employer watchlist. A profile adds fit scores, eligibility checks, alerts and tailored resumes.

**Open:** https://job-radar-ai-delta.vercel.app. Sign in with your email and password. There is one admin account, and new sign-ups are closed.

---

## Personalize it (about 15 minutes)

### 1. Create your profile (**Profiles**)
1. Click **New profile** and give it a label, for example "Backend roles".
2. Fill in the fields that decide which jobs you can apply for. These matter most:
   - **Current country**, **Work authorization** and whether you need sponsorship.
   - **Time zone**, using its full name, for example `America/New_York`.
   - **Work arrangement** (remote, hybrid or onsite) and **Employment type**.
   - **Desired roles**, **Minimum salary**, **Excluded companies** and **Excluded technologies**.
3. Add **skills** and **experience**, or import them from your resume (step 2).
4. Click **Save profile**.

> Only **approved** skills and experience count for matching. Items marked "Not approved" are ignored.

### 2. Upload your resume (**Resumes**)
1. Upload a PDF, DOCX, TXT or JSON Resume file, up to 4 MB. The original file is kept unchanged.
2. JobRadar extracts your skills, roles and education as a **draft**.
3. Tick the items that are correct and click **Approve selected**. Fix anything in the **Verification issues** list first.
4. Optional: create a **master resume version** for each kind of role you apply for, such as Backend or Data. Tailoring then picks the best version for each job.

### 3. Add the employers to watch (**Employer watchlist**)
1. Click **Add company** and enter the name. You can also set a **Priority**: dream employers rank higher.
2. Choose the **Source type** and enter the board identifier, which is in the company's careers page URL:

   | If the careers page looks like… | Source type | Board identifier |
   |---|---|---|
   | `boards.greenhouse.io/stripe` | Greenhouse | `stripe` |
   | `jobs.lever.co/spotify` | Lever | `spotify` |
   | `jobs.ashbyhq.com/notion` | Ashby | `notion` |

3. Click **Check all now**.

> **The first check of each company is a baseline.** It records the jobs that are already open, without marking them "new" or alerting you. From then on, only jobs published after that point count as new.

**Many companies at once:** use **Bulk import CSV/JSON** with the example format shown on the page.

---

## Daily use

### When does it check?
- **When you open the app**: any employer not checked in the last hour is checked. The top bar shows progress.
- **Automatically once a day**, at 12:00 UTC (7 AM New York, 1 PM London).
- **Whenever you like**: click **Check all now** on the Watchlist, or **Run now** for a single company.

### Find jobs (**Live job feed** and **Dashboard**)
- The **Dashboard** shows the past 24 hours: new jobs, high-priority matches and how many jobs you're eligible for.
- The **Live job feed** lists every open job. You can filter by search terms, location, minimum fit score, salary and posting date, and sort by **Priority**, **Fit score** or date. Use **Saved searches** to keep filters you use often.
- **Import a job** adds one posting you found elsewhere.

### Decide on a job (open a job)
Each job page shows:
- **Eligibility**: whether you can apply, based on location, authorization, sponsorship and your exclusions. Items marked **Unknown** are *not* treated as eligible; check **Verify before applying**.
- **Fit score** and **Why this score**: the skills you have, the required and preferred skills you're missing, and your relevant experience.
- **Application priority**: fit, freshness and employer priority combined.
- **Freshness**: when the job was first seen, published, or republished. A reposted job isn't new.

Then:
- **Shortlist & track** adds the job to Applications.
- **Tailor resume** builds a resume (and cover letter) for this job from your approved facts only. Missing qualifications are listed separately and **never added** to your resume.
- **Official application ↗** opens the employer's page, where you apply.

### Track applications (**Applications**)
- Update the **Status** as you go (shortlisted → ready to apply → applied → recruiter screening → technical assessment → interview → offer, or rejected or withdrawn), and add notes, recruiter details, a follow-up date and interviews.
- **Add external application** tracks a job you applied to outside JobRadar.

### Alerts (**Notifications**)
- Every high-priority match creates **one** in-app alert. Reposts and duplicates never alert twice.
- You can set thresholds in the profile: **Immediate alert at priority ≥** and **Digest at priority ≥**.
- Email, Telegram and Slack delivery need extra server setup that isn't configured yet, so alerts appear in the app for now.

### See progress (**Analytics**)
Here you can see jobs discovered, applications per day, response, interview and offer rates, and results by job source and resume version. A "—" means there's no data yet, which is different from zero.

### Check everything is working (**Settings & health**)
- **Source health** shows each company's last success, its failures and the last error. A failing source usually has a wrong board identifier.
- Check **System** if something seems off.

---

## Tips
- Jobs found since your last visit carry a green **New** tag. Click **N new since your last visit** above the list to see only those.
- Press **/** to jump to the search box. Click a company name to see only that company's jobs.
- The feed remembers your search, filters and page (they're in the address), so Back from a job returns to the same spot, and you can bookmark a search in your browser.
- You stay signed in for 60 days. **Sign out** is at the bottom of the menu.
- After editing your profile, click **Re-run matching** to update the scores.
- Keep **Excluded technologies** and **Excluded companies** short. Anything listed there makes jobs ineligible.
- Use **Check all now** when you're about to job-hunt, so the feed is fresh.
- Matching works without AI. If an Anthropic API key is added later (`JOBRADAR_LLM_PROVIDER=anthropic` and `ANTHROPIC_API_KEY` in Vercel), the AI commentary and tailoring improve. Spending is capped at $30 a month.

## Limits on the free Vercel plan
- Automatic checks run once a day. After upgrading to Pro, they can run every few minutes (see README → Deploying on Vercel).
- Each check covers up to 40 companies at a time. Click **Check all now** again if it reports some remaining.
- Resume uploads are limited to 4 MB.
