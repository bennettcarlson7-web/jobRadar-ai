import { Link } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { api } from "../services/api";
import type { Dashboard, FeedResponse, Health } from "../types/api";
import { useCandidate } from "../hooks/useCandidate";
import { Badge, Card, Empty, ErrorState, Loading, Notice, PageHeader } from "../components/ui";
import { Bar, EligibilityBadge, MetricTile, PriorityBadge } from "../components/badges";
import { JobCard } from "../components/JobCard";
import { ReadinessCard } from "../features/Readiness";
import { setReviewQueue } from "../features/reviewQueue";
import type { NextAction, NotificationSummary, SourceProblem } from "../types/api";

export function DashboardPage() {
  const { candidateId, candidate, isLoading } = useCandidate();
  const dash = useQuery({
    queryKey: ["dashboard", candidateId],
    queryFn: () => api.get<Dashboard>(`/candidates/${candidateId}/dashboard`),
    enabled: candidateId != null,
    refetchInterval: 60_000,
  });
  const top = useQuery({
    queryKey: ["jobs", candidateId, "top"],
    queryFn: () => api.get<FeedResponse>(`/jobs?candidate_id=${candidateId}&freshness_hours=24&sort=priority&limit=6`),
    enabled: candidateId != null,
  });
  const health = useQuery({ queryKey: ["health"], queryFn: () => api.get<Health>("/system/health"), refetchInterval: 60_000 });

  if (isLoading) return <Loading />;
  if (candidateId == null) return <LatestJobs />;

  // Same count as the warning below: failing, degraded and switched-off sources.
  const failing = dash.data?.source_problems?.length
    ?? (health.data?.sources.by_status.failing ?? 0) + (health.data?.sources.by_status.degraded ?? 0);
  const elig = dash.data?.eligibility;
  const eligTotal = elig ? elig.eligible + elig.needs_review + elig.ineligible : 0;

  return (
    <div className="space-y-5">
      <PageHeader
        title="Dashboard"
        subtitle={candidate ? `Monitoring for ${candidate.label}` : undefined}
        actions={health.data && (
          <Badge tone={failing ? "amber" : "green"}>
            {health.data.sources.total} sources · {failing ? `${failing} need attention` : "all healthy"}
          </Badge>
        )}
      />

      <ReadinessCard candidateId={candidateId} compact />

      {dash.data?.source_problems?.length ? (
        <SourceProblems problems={dash.data.source_problems} />
      ) : failing > 0 ? (
        <Notice tone="amber">
          {failing} job source{failing === 1 ? " is" : "s are"} failing or degraded. Results from other sources are
          unaffected. <Link className="underline" to="/settings">Check source health</Link>.
        </Notice>
      ) : null}

      <Card>
        {dash.isLoading ? (
          <Loading />
        ) : dash.error ? (
          <ErrorState error={dash.error} onRetry={() => dash.refetch()} />
        ) : (
          <div className="grid grid-cols-2 gap-5 md:grid-cols-5">
            <MetricTile label="Newly published (24h)" metric={dash.data?.jobs_published_24h} />
            <MetricTile label="Newly discovered (24h)" metric={dash.data?.jobs_discovered_24h} />
            <MetricTile label="High-priority matches (24h)" metric={dash.data?.high_priority_24h} />
            <MetricTile
              label="Average detection time"
              metric={dash.data?.average_detection_minutes}
              format={(v) => (v < 120 ? `${Math.round(v)} min` : `${(v / 60).toFixed(1)} h`)}
            />
            <MetricTile label="Applications today" metric={dash.data?.applications_today} />
          </div>
        )}
      </Card>

      <div className="grid gap-5 lg:grid-cols-3">
        <div className="space-y-5 lg:col-span-2">
          <NextActions actions={dash.data?.next_actions} />
          <div>
          <div className="mb-2 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-900 dark:text-white">Live opportunities</h2>
            <span className="flex items-center gap-2">
              <Badge>Last 24 hours</Badge>
              <Link to="/jobs" className="text-sm text-brand-600 hover:underline">
                Open feed →
              </Link>
            </span>
          </div>
          {top.isLoading ? (
            <Loading />
          ) : top.error ? (
            <ErrorState error={top.error} onRetry={() => top.refetch()} />
          ) : top.data && top.data.items.length ? (
            <div className="space-y-3">
              {top.data.items.map((j) => (
                <JobCard key={j.id} job={j} timeZone={candidate?.timezone} />
              ))}
            </div>
          ) : (
            <Empty title="No new matching jobs in the last 24 hours">
              Jobs that already existed when monitoring started are in the <Link className="text-brand-600" to="/jobs">feed</Link>.
            </Empty>
          )}
          {top.data && top.data.pending_analysis > 0 && (
            <p className="mt-2 text-xs text-slate-500">{top.data.pending_analysis} newly collected jobs are still being analyzed.</p>
          )}
          </div>
        </div>

        <div className="space-y-5">
        <Card title="Open jobs by eligibility">
          {!elig ? (
            <Loading />
          ) : eligTotal === 0 ? (
            <p className="text-sm text-slate-500">No matched jobs yet.</p>
          ) : (
            <div className="space-y-3 text-sm">
              {(
                [
                  ["Eligible", elig.eligible, "bg-emerald-500"],
                  ["Needs verification", elig.needs_review, "bg-amber-400"],
                  ["Ineligible", elig.ineligible, "bg-rose-400"],
                ] as const
              ).map(([label, n, tone]) => (
                <div key={label}>
                  <div className="mb-1 flex justify-between">
                    <span>{label}</span>
                    <span className="tabular-nums text-slate-500">{n}</span>
                  </div>
                  <Bar value={n} max={eligTotal} tone={tone} />
                </div>
              ))}
              <p className="pt-1 text-xs text-slate-500">
                Ineligible jobs are hidden from the feed by default. Missing information is never counted as eligible.
              </p>
            </div>
          )}
        </Card>
        <NotificationStatus n={dash.data?.notifications} />
        </div>
      </div>
    </div>
  );
}

/** Dashboard before any profile exists: the newest jobs from watched employers, no scoring. */
function LatestJobs() {
  const latest = useQuery({
    queryKey: ["jobs", null, "latest"],
    queryFn: () => api.get<FeedResponse>("/jobs?sort=published&limit=10"),
  });
  const health = useQuery({ queryKey: ["health"], queryFn: () => api.get<Health>("/system/health") });
  return (
    <div className="space-y-5">
      <PageHeader
        title="Dashboard"
        subtitle={health.data?.mode.job_scope === "remote_us"
          ? "The newest remote jobs open to the US, from watched employers"
          : "The newest jobs from watched employers"}
      />
      <Notice>
        No profile needed to browse: JobRadar checks employers automatically and lists their newest jobs.{" "}
        <Link to="/candidates" className="font-medium underline">
          Upload your CV
        </Link>{" "}
        to see fit scores and eligibility and to get alerts. New here? Read{" "}
        <Link to="/guide" className="font-medium underline">
          How to use
        </Link>
        .
      </Notice>
      <div className="grid gap-3 sm:grid-cols-2">
        <Stat label={health.data?.mode.job_scope === "remote_us" ? "Open remote US jobs" : "Open jobs"} value={latest.data?.total} />
        <Stat label="Employers watched" value={health.data?.sources.total} />
      </div>
      <Card
        title="Newest jobs"
        action={
          <Link to="/jobs" className="text-sm text-brand-600 hover:underline">
            See all →
          </Link>
        }
      >
        {latest.isLoading ? (
          <Loading label="Loading jobs…" />
        ) : latest.error ? (
          <ErrorState error={latest.error} onRetry={() => latest.refetch()} />
        ) : latest.data?.items.length ? (
          <div className="space-y-3">
            {latest.data.items.map((j) => (
              <JobCard key={j.id} job={j} showScore={false} />
            ))}
          </div>
        ) : (
          <Empty title="Jobs are on their way">
            Watched employers are checked automatically. Their open roles appear here after the first check.
          </Empty>
        )}
      </Card>
    </div>
  );
}

function Stat({ label, value }: { label: string; value: number | undefined }) {
  return (
    <Card>
      <div className="text-xs text-slate-500">{label}</div>
      <div className="mt-1 text-2xl font-semibold tabular-nums text-slate-900 dark:text-white">{value ?? "—"}</div>
    </Card>
  );
}


function NextActions({ actions }: { actions?: NextAction[] }) {
  if (!actions) return null;
  return (
    <Card title="Your next actions" action={<Link to="/jobs" className="text-sm text-brand-600 hover:underline">All jobs →</Link>}>
      {actions.length === 0 ? (
        <p className="text-sm text-slate-500">
          Nothing to apply to right now. Apply-now and review matches appear here as employers publish them.
        </p>
      ) : (
        <ol className="divide-y divide-slate-100 dark:divide-slate-800">
          {actions.map((a) => (
            <li key={a.posting_id} className="flex flex-wrap items-center gap-2 py-2 text-sm">
              <Link
                to={`/jobs/${a.posting_id}`}
                onClick={() => setReviewQueue(actions.map((x) => x.posting_id), "/")}
                className="font-medium text-slate-900 hover:text-brand-700 dark:text-white"
              >
                {a.title}
              </Link>
              <span className="text-slate-500">· {a.company}</span>
              <PriorityBadge value={a.priority_label} />
              {a.eligibility !== "eligible" && <EligibilityBadge value={a.eligibility} />}
              {a.confidence_label === "low" && <Badge>Low confidence</Badge>}
              <span className="ml-auto tabular-nums text-slate-500">{a.fit_score != null ? `${Math.round(a.fit_score)}% fit` : ""}</span>
              {a.recommended_action && <p className="w-full text-xs text-slate-500">{a.recommended_action}</p>}
            </li>
          ))}
        </ol>
      )}
    </Card>
  );
}

function SourceProblems({ problems }: { problems: SourceProblem[] }) {
  return (
    <Notice tone="amber">
      <div className="font-medium">
        {problems.length} job source{problems.length === 1 ? " needs" : "s need"} attention. Other sources are unaffected.
      </div>
      <ul className="mt-1 space-y-0.5 text-xs">
        {problems.slice(0, 4).map((p) => (
          <li key={p.source_id}>
            <b>{p.company}</b> ({p.kind}, {p.status}){p.reason ? `: ${p.reason}` : ""}
          </li>
        ))}
      </ul>
      <Link className="mt-1 inline-block text-xs underline" to="/watchlist">Open the employer watchlist</Link>
    </Notice>
  );
}

export function NotificationStatus({ n }: { n?: NotificationSummary }) {
  if (!n) return null;
  const sent = n.last_7_days.sent ?? 0;
  const failed = (n.last_7_days.failed ?? 0) + (n.last_7_days.skipped ?? 0);
  const misconfigured = n.channels.filter((c) => c.on_profile && !c.server_ready).map((c) => c.channel);
  return (
    <Card title="Alerts" action={<Link to="/notifications" className="text-sm text-brand-600 hover:underline">Open</Link>}>
      <p className="text-sm">
        {n.unread_alerts} unread in-app alert{n.unread_alerts === 1 ? "" : "s"}.{" "}
        {n.active.length ? `Also sent by ${n.active.join(" and ")}.` : "No email, Telegram or Slack alerts set up."}
      </p>
      {(sent > 0 || failed > 0) && (
        <p className="mt-1 text-xs text-slate-500">Last 7 days: {sent} delivered{failed ? `, ${failed} not delivered` : ""}.</p>
      )}
      {misconfigured.length > 0 && (
        <p className="mt-1 text-xs text-amber-700 dark:text-amber-400">
          {misconfigured.join(", ")} is set on your profile but not configured on the server, so it can't send.
        </p>
      )}
      {n.last_problem && <p className="mt-1 text-xs text-rose-600">Last problem: {n.last_problem}</p>}
    </Card>
  );
}
