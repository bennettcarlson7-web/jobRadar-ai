import type { ReactNode } from "react";
import { Link } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { api } from "../services/api";
import type { Health } from "../types/api";
import { Card, Notice, PageHeader } from "../components/ui";

/** In-app user guide. Keep in sync with docs/USER_GUIDE.md. */
export function GuidePage() {
  const health = useQuery({ queryKey: ["health"], queryFn: () => api.get<Health>("/system/health") });
  const onVercel = health.data?.mode.platform === "vercel";

  return (
    <div className="max-w-3xl space-y-5">
      <PageHeader
        title="How to use JobRadar"
        subtitle="Set up once, then check the feed for new roles that fit you."
      />

      <Notice>
        JobRadar watches the job boards of companies you choose and spots roles as soon as they are published. It
        checks each role against your profile and alerts you to the ones worth applying for. It{" "}
        <strong>never applies or contacts employers for you</strong>. You always apply on the employer's official page.
      </Notice>

      <Card title="Working as a team">
        <ul className="list-disc space-y-1.5 pl-5 text-sm text-slate-700 dark:text-slate-300">
          <li><B>Managers</B> add people in <Go to="/team">Team members</Go> (each with their own login), record each
            candidate's consent and choose their bidders in <Go to="/candidates">Candidates</Go>, and follow results in the
            Overview. New matching jobs fill the work pool in <Go to="/assignments">Assignments</Go> automatically.</li>
          <li><B>Bidders</B> work from <Go to="/workspace">My workspace</Go>: claim, start, generate drafts from the
            candidate's approved facts, send for review when asked, apply on the official page, then record the submission
            with its confirmation. J/K moves through the queue.</li>
          <li><B>Reviewers</B> approve or correct applications in <Go to="/reviews">Quality reviews</Go>.</li>
          <li>Nothing is ever submitted or sent to employers automatically, and duplicate applications for the same
            candidate and job are blocked.</li>
        </ul>
      </Card>

      <Card title="Live application tracking">
        <ul className="list-disc space-y-1.5 pl-5 text-sm text-slate-700 dark:text-slate-300">
          <li>The <Go to="/tracking">Live tracker</Go> shows every submitted application, the latest employer activity,
            upcoming interviews and pending assessments, and updates by itself while it is open.</li>
          <li>Candidates connect the mailbox they apply from (Gmail or Outlook) in <Go to="/profile">Profile &amp; CV</Go>.
            Access is read-only, only recruitment emails are read, and it can be disconnected at any time. Without a
            connected mailbox, the team can add an email by hand on the candidate's tracking page.</li>
          <li>Confirmations, interview invitations, assessments, offers and rejections update the right application's
            status and timeline. When JobRadar is unsure, the email waits in the <Go to="/actions">Action center</Go>
            for a person to decide instead of changing anything.</li>
          <li>The Action center also lists what to do next (send availability, prepare for an interview, follow up)
            with suggested reply drafts. Drafts are never sent automatically.</li>
          <li>Statuses only move forward. A manager can correct a mistake from the application's timeline; the reason
            is kept.</li>
        </ul>
      </Card>

      <Card title="Browse right away, no setup needed">
        <p className="text-sm text-slate-700 dark:text-slate-300">
          You don't need a profile or resume to see jobs. JobRadar starts with 28 well-known employers, such as
          Stripe, Airbnb, Spotify and Notion, and checks them automatically, so <Go to="/operations">Daily operations</Go> and{" "}
          <Go to="/jobs">Live job feed</Go> list their newest jobs. Only <B>remote jobs open to the US</B> are kept: a role
          is included when its location names the US (or North America) or it is remote with no country limit. You can remove any of them or add your own in the{" "}
          <Go to="/watchlist">Employer watchlist</Go>. The setup below adds what only a profile can give: fit scores,
          eligibility checks, alerts and tailored resumes.
        </p>
      </Card>

      <Card title="Personalize it (about 5 minutes)">
        <ol className="space-y-4">
          <Step n={1} title={<>Upload your CV in <Go to="/profile">Profile &amp; CV</Go></>}>
            <p>
              Click <B>Upload CV</B> (or drop the file on the box): PDF, Word (.docx), text or JSON Resume, up to 4 MB.
              Your profile is filled in from it: name, contact details, headline, summary, years of experience, desired
              role, every skill and every job. A master resume is created for tailoring, and every job is then scored
              against your profile.
            </p>
            <Tip>
              Uploading a newer CV later only adds what's missing. Anything you typed yourself is never overwritten.
            </Tip>
          </Step>

          <Step n={2} title="Check it and add what a CV can't say">
            <p>
              A CV never states your <B>work authorization</B>, so add it under <B>Work authorization</B> (for example
              US, Citizen). Without it, jobs show as "needs review" instead of eligible. Also check your current
              country, minimum salary and any companies or technologies to exclude, then click <B>Save profile</B>. Remove
              any skill or role the CV reader got wrong.
            </p>
            <Tip>Only <B>approved</B> skills and experience count for matching. Everything from your CV starts approved.</Tip>
          </Step>

          <Step n={3} title={<>Add employers in the <Go to="/watchlist">Employer watchlist</Go></>}>
            <p>
              Click <B>Add company</B>, enter the name and choose a priority (dream employers rank higher). Then pick the
              source type and enter the board identifier, which is in the company's careers page URL:
            </p>
            <div className="mt-2 overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="text-xs uppercase text-slate-500">
                  <tr>
                    <th className="py-1 pr-4 font-medium">Careers page</th>
                    <th className="py-1 pr-4 font-medium">Source type</th>
                    <th className="py-1 font-medium">Board identifier</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                  <Row url="boards.greenhouse.io/stripe" type="Greenhouse" id="stripe" />
                  <Row url="jobs.lever.co/spotify" type="Lever" id="spotify" />
                  <Row url="jobs.ashbyhq.com/notion" type="Ashby" id="notion" />
                </tbody>
              </table>
            </div>
            <p className="mt-2">
              Then click <B>Check all now</B>. To add many companies at once, use <B>Bulk import CSV/JSON</B>.
            </p>
            <Tip>
              The <B>first check of each company is a baseline</B>. It records the jobs already open without marking them
              new or alerting you. Only jobs published after that point count as new.
            </Tip>
          </Step>
        </ol>
      </Card>

      <Card title="When does it check?">
        <ul className="list-disc space-y-1 pl-5">
          {onVercel ? (
            <li>
              <B>Automatically once a day</B>, at 12:00 UTC (7 AM New York, 1 PM London).
            </li>
          ) : (
            <li>
              <B>Automatically</B>, every few minutes, following each company's poll interval.
            </li>
          )}
          <li>
            <B>When you open the app</B>, any employer not checked in the last hour is checked. The top bar shows
            progress and when jobs were last checked.
          </li>
          <li>
            <B>Whenever you like</B>: click <B>Check all now</B> on the <Go to="/watchlist">Watchlist</Go>, or{" "}
            <B>Run now</B> for a single company.
          </li>
        </ul>
      </Card>

      <Card title="Daily use">
        <dl className="space-y-3">
          <Item title={<Go to="/jobs">Find jobs</Go>}>
            The <Go to="/">Dashboard</Go> shows the past 24 hours. The <Go to="/jobs">Live job feed</Go> lists every open
            job, filtered by search terms, location, fit score, salary and posting date, and sorted by priority. Use{" "}
            <B>Saved searches</B> to keep filters you use often. <B>Import a job</B> adds a posting you found elsewhere.
          </Item>
          <Item title="Decide on a job">
            Open a job to see its <B>Eligibility</B>, <B>Fit score</B> (the skills you have and those you're missing),{" "}
            <B>Application priority</B> and <B>Freshness</B>. Items marked <B>Unknown</B> are not treated as eligible:
            check <B>Verify before applying</B>. A reposted job isn't new.
          </Item>
          <Item title="Act on it">
            <B>Shortlist & track</B> adds the job to <Go to="/applications">Applications</Go>. <B>Tailor resume</B>{" "}
            builds a resume and cover letter from your approved facts only. Missing qualifications are listed and never
            added. <B>Official application ↗</B> opens the employer's page, where you apply.
          </Item>
          <Item title={<Go to="/applications">Track applications</Go>}>
            Update the status as you go, from applied through interview to offer, and add notes, recruiter details,
            follow-up dates and interviews. <B>Add external application</B> tracks one you applied to elsewhere.
          </Item>
          <Item title={<Go to="/notifications">Alerts</Go>}>
            Each strong match creates one in-app alert. Reposts and duplicates never alert twice. You can set alert
            thresholds in your profile. Email, Telegram and Slack need extra server setup (shown in{" "}
            <Go to="/settings">Settings</Go>).
          </Item>
          <Item title={<Go to="/analytics">Analytics</Go>}>
            Jobs discovered, applications, response and interview rates, and results by source and resume version. A
            "—" means no data yet, which is different from zero.
          </Item>
          <Item title={<Go to="/settings">Settings & health</Go>}>
            <B>Source health</B> shows each company's last success and last error. A failing source usually has a wrong
            board identifier.
          </Item>
        </dl>
      </Card>

      <Card title="Tips">
        <ul className="list-disc space-y-1 pl-5">
          <li>
            The dashboard's <B>Your next actions</B> lists the best jobs to apply to. On a job page, <B>Next job</B> (or
            the <B>J</B> key) moves through the list you came from, and <B>Not interested</B> hides a job and moves on.
          </li>
          <li>
            Every match shows four separate things: <B>eligibility</B> (can you apply), <B>fit</B> (how well it matches),
            <B> priority</B> (what to do first) and <B>confidence</B> (how much evidence is behind the fit score; low means
            the posting or your profile has little to compare).
          </li>
          <li>
            Management roles are hidden unless you tick <B>Management</B> under Role type on your profile, or use
            <B> Include management roles</B> in the feed.
          </li>
          <li>
            Jobs found since your last visit carry a green <B>New</B> tag. Click{" "}
            <B>N new since your last visit</B> above the list to see only those.
          </li>
          <li>Press <B>/</B> to jump to the search box. Click a company name to see only that company's jobs.</li>
          <li>The feed remembers your search, filters and page, so Back from a job returns to the same spot.</li>
          <li>After editing your profile, click <B>Re-run matching</B> to update the scores.</li>
          <li>Keep exclusions short. Any excluded company or technology makes a job ineligible.</li>
          <li>Click <B>Check all now</B> before a job-hunting session so the feed is fresh.</li>
          {onVercel && (
            <li>
              Each check covers up to 40 companies at a time. If it reports some remaining, click <B>Check all now</B>{" "}
              again.
            </li>
          )}
        </ul>
      </Card>
    </div>
  );
}

function Step({ n, title, children }: { n: number; title: ReactNode; children: ReactNode }) {
  return (
    <li className="flex gap-3">
      <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-brand-600 text-xs font-semibold text-white">
        {n}
      </span>
      <div className="min-w-0 flex-1 space-y-2 text-sm text-slate-700 dark:text-slate-300">
        <h3 className="font-semibold text-slate-900 dark:text-slate-100">{title}</h3>
        {children}
      </div>
    </li>
  );
}

function Item({ title, children }: { title: ReactNode; children: ReactNode }) {
  return (
    <div className="text-sm">
      <dt className="font-semibold text-slate-900 dark:text-slate-100">{title}</dt>
      <dd className="mt-0.5 text-slate-700 dark:text-slate-300">{children}</dd>
    </div>
  );
}

function Row({ url, type, id }: { url: string; type: string; id: string }) {
  return (
    <tr>
      <td className="py-1 pr-4"><code>{url}</code></td>
      <td className="py-1 pr-4">{type}</td>
      <td className="py-1"><code>{id}</code></td>
    </tr>
  );
}

function Tip({ children }: { children: ReactNode }) {
  return <p className="rounded-lg bg-slate-50 px-3 py-2 text-slate-600 dark:bg-slate-800/60 dark:text-slate-400">{children}</p>;
}

function Go({ to, children }: { to: string; children: ReactNode }) {
  return <Link to={to} className="text-brand-600 hover:underline dark:text-brand-500">{children}</Link>;
}

function B({ children }: { children: ReactNode }) {
  return <strong className="font-semibold text-slate-900 dark:text-slate-100">{children}</strong>;
}
