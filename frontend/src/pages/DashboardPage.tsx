import { Link } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { api } from "../services/api";
import type { Dashboard, FeedResponse, Health } from "../types/api";
import { useCandidate } from "../hooks/useCandidate";
import { Badge, Card, Empty, ErrorState, Loading, Notice, PageHeader } from "../components/ui";
import { Bar, MetricTile } from "../components/badges";
import { JobCard } from "../components/JobCard";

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

  const failing = (health.data?.sources.by_status.failing ?? 0) + (health.data?.sources.by_status.degraded ?? 0);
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

      {failing > 0 && (
        <Notice tone="amber">
          {failing} job source{failing === 1 ? " is" : "s are"} failing or degraded. Results from other sources are
          unaffected. <Link className="underline" to="/settings">Check source health</Link>.
        </Notice>
      )}

      <Card>
        {dash.isLoading ? (
          <Loading />
        ) : dash.error ? (
          <ErrorState error={dash.error} onRetry={() => dash.refetch()} />
        ) : (
          <div className="grid grid-cols-2 gap-5 md:grid-cols-4">
            <MetricTile label="New jobs today" metric={dash.data?.jobs_discovered_today} />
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
        <div className="lg:col-span-2">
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
          Create a profile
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
