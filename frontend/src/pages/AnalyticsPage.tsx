import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../services/api";
import type { Analytics, Metric } from "../types/api";
import { useCandidate } from "../hooks/useCandidate";
import { pct } from "../services/format";
import { Bar, MetricTile } from "../components/badges";
import { Card, ErrorState, Loading, PageHeader, Select } from "../components/ui";
import { NeedCandidate } from "../components/NeedCandidate";

function RateTile({ label, m }: { label: string; m: Metric }) {
  return (
    <div>
      <div className="text-xs text-slate-500">{label}</div>
      <div className="mt-1 text-2xl font-semibold tabular-nums">{m.value == null ? "—" : pct(m.value)}</div>
      <div className="text-xs text-slate-500">{m.value == null ? m.note ?? "No data yet" : `of ${m.n}`}</div>
    </div>
  );
}

export function AnalyticsPage() {
  const { candidateId, isLoading } = useCandidate();
  const [days, setDays] = useState(30);
  const q = useQuery({
    queryKey: ["analytics", candidateId, days],
    queryFn: () => api.get<Analytics>(`/candidates/${candidateId}/analytics?days=${days}`),
    enabled: candidateId != null,
  });
  if (isLoading) return <Loading />;
  if (candidateId == null) return <NeedCandidate />;
  const a = q.data;
  const maxDay = Math.max(1, ...(a?.applications_per_day.map((d) => d.count) ?? [1]));
  const budget = a?.ai.budget;
  return (
    <div className="space-y-4">
      <PageHeader
        title="Analytics"
        subtitle="Computed only from recorded activity. “—” means no data yet, which is different from zero."
        actions={
          <Select value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="Window">
            <option value={7}>Last 7 days</option>
            <option value={30}>Last 30 days</option>
            <option value={90}>Last 90 days</option>
          </Select>
        }
      />
      {q.isLoading ? (
        <Loading />
      ) : q.error || !a ? (
        <ErrorState error={q.error} onRetry={() => q.refetch()} />
      ) : (
        <>
          <Card title="Discovery">
            <div className="grid grid-cols-2 gap-5 md:grid-cols-4">
              <MetricTile label="Jobs discovered today" metric={a.dashboard.jobs_discovered_today} />
              <MetricTile label="Jobs discovered (24h)" metric={a.dashboard.jobs_discovered_24h} />
              <MetricTile label="High-priority matches (24h)" metric={a.dashboard.high_priority_24h} />
              <MetricTile label="Average detection latency" metric={a.dashboard.average_detection_minutes} format={(v) => `${Math.round(v)} min`} />
            </div>
            <div className="mt-4 flex flex-wrap gap-4 text-sm">
              <span>Eligible: <b>{a.dashboard.eligibility.eligible}</b></span>
              <span>Needs verification: <b>{a.dashboard.eligibility.needs_review}</b></span>
              <span>Ineligible: <b>{a.dashboard.eligibility.ineligible}</b></span>
            </div>
          </Card>

          <Card title="Applications">
            <div className="grid grid-cols-2 gap-5 md:grid-cols-4">
              <RateTile label="Recruiter response rate" m={a.recruiter_response_rate} />
              <RateTile label="Interview conversion" m={a.interview_conversion_rate} />
              <RateTile label="Offer conversion (of interviews)" m={a.offer_conversion_rate} />
              <MetricTile label="Avg. posting → application" metric={a.avg_posting_to_application_hours} format={(v) => `${v.toFixed(1)} h`} />
            </div>
            <div className="mt-5">
              <div className="mb-2 text-xs font-medium text-slate-500">Applications per day</div>
              <div className="flex h-28 items-end gap-0.5" role="img" aria-label="Applications per day">
                {a.applications_per_day.map((d) => (
                  <div key={d.date} className="group relative flex-1" title={`${d.date}: ${d.count}`}>
                    <div
                      className="w-full rounded-t bg-brand-500"
                      style={{ height: `${(d.count / maxDay) * 100}%`, minHeight: d.count ? 2 : 0 }}
                    />
                  </div>
                ))}
              </div>
              <div className="mt-1 flex justify-between text-xs text-slate-400">
                <span>{a.applications_per_day[0]?.date}</span>
                <span>{a.applications_per_day.at(-1)?.date}</span>
              </div>
            </div>
          </Card>

          <div className="grid gap-4 lg:grid-cols-2">
            <Card title="By job source">
              <Table
                head={["Source", "New jobs", "Applied", "Responses", "Interviews"]}
                rows={a.by_source.map((r) => [r.source, r.new_jobs, r.applied, r.responses, r.interviews])}
                empty="No source activity in this window."
              />
            </Card>
            <Card title="By resume version">
              <Table
                head={["Resume", "Applied", "Responses", "Interviews"]}
                rows={a.by_resume_version.map((r) => [r.resume_version, r.applied, r.responses, r.interviews])}
                empty="No submitted applications yet."
              />
            </Card>
            <Card title="AI usage and cost">
              {budget && (
                <div className="space-y-2 text-sm">
                  <div className="flex justify-between"><span>Tokens today</span><span className="tabular-nums">{budget.tokens_today.toLocaleString()} / {budget.daily_token_budget.toLocaleString()}</span></div>
                  <Bar value={budget.tokens_today} max={budget.daily_token_budget} />
                  <div className="flex justify-between"><span>Cost this month</span><span className="tabular-nums">${budget.cost_month_usd.toFixed(2)} / ${budget.monthly_cost_cap_usd.toFixed(2)}</span></div>
                  <Bar value={budget.cost_month_usd} max={budget.monthly_cost_cap_usd} tone="bg-sky-500" />
                  {budget.exhausted && <p className="text-amber-600">Budget reached: deterministic fallbacks are in use.</p>}
                </div>
              )}
              <div className="mt-3">
                <Table
                  head={["Purpose", "Calls", "Tokens", "Cost", "Cache hits"]}
                  rows={a.ai.by_purpose.map((r) => [r.purpose, r.calls, r.tokens.toLocaleString(), `$${r.cost_usd.toFixed(4)}`, r.cache_hits])}
                  empty="No AI calls recorded (AI may be disabled; matching still works)."
                />
              </div>
            </Card>
            <Card title="Source failure rates (7 days)">
              <Table
                head={["Source", "Runs", "Failed", "Failure rate"]}
                rows={a.source_failure_rates.map((r) => [`${r.kind}: ${r.board}`, r.runs, r.failed, r.failure_rate == null ? "—" : pct(r.failure_rate, 1)])}
                empty="No collection runs in the last 7 days."
              />
            </Card>
          </div>
        </>
      )}
    </div>
  );
}

function Table({ head, rows, empty }: { head: string[]; rows: (string | number)[][]; empty: string }) {
  if (!rows.length) return <p className="text-sm text-slate-500">{empty}</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead className="text-xs text-slate-500">
          <tr>{head.map((h) => <th key={h} className="pb-1 font-medium">{h}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i} className="border-t border-slate-100 dark:border-slate-800">
              {r.map((c, j) => <td key={j} className="py-1 tabular-nums">{c}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
