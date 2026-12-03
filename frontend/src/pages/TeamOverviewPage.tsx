import { useState } from "react";
import { Link } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { api, qs } from "../services/api";
import type { Overview } from "../types/team";
import { useTeam } from "../hooks/useTeam";
import { useCandidate } from "../hooks/useCandidate";
import { APPLICATION_LABELS, Kpi, Table, num, pct } from "../components/teamUi";
import { Button, Card, Empty, ErrorState, Input, Loading, PageHeader, Select } from "../components/ui";

const KPIS: [string, string][] = [
  ["active_candidates", "Active candidates"],
  ["active_bidders", "Active bidders"],
  ["new_opportunities_today", "New eligible opportunities today"],
  ["applications_today", "Applications submitted today"],
  ["awaiting_review", "Awaiting review"],
  ["recruiter_responses", "Recruiter responses"],
  ["interviews_scheduled", "Interviews scheduled"],
  ["interview_conversion", "Interview conversion"],
  ["average_quality", "Average application quality"],
  ["avg_posting_to_application_hours", "Posting → application"],
];

function isoDay(d: Date): string {
  return d.toISOString().slice(0, 10);
}

/** Manager command center: real recorded activity only (synthetic demo data is excluded by the server). */
export function TeamOverviewPage({ analytics = false }: { analytics?: boolean }) {
  const team = useTeam();
  const { candidates } = useCandidate();
  const [period, setPeriod] = useState<"day" | "week" | "month" | "custom">("week");
  const today = new Date();
  const [start, setStart] = useState(isoDay(new Date(today.getTime() - 30 * 864e5)));
  const [end, setEnd] = useState(isoDay(today));
  const [f, setF] = useState({ candidate_id: "", bidder_id: "", source_kind: "", role_family: "", status: "", min_quality: "", min_match: "" });
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const filtered = period === "custom" || Object.values(f).some(Boolean);
  const q = useQuery({
    queryKey: ["team-overview", period, start, end, f],
    queryFn: () =>
      !filtered
        ? api.get<Overview>(`/work/analytics/report${qs({ period, tz })}`)
        : api.get<Overview>(`/work/analytics/overview${qs({
            ...f,
            tz,
            start: period === "custom" ? new Date(start).toISOString() : new Date(Date.now() - ({ day: 1, week: 7, month: 30, custom: 30 }[period]) * 864e5).toISOString(),
            end: period === "custom" ? new Date(new Date(end).getTime() + 864e5).toISOString() : null,
          })}`),
  });
  const d = q.data;
  const series = d?.submissions_per_day ?? [];
  const max = Math.max(1, ...series.map((s) => s.count));
  const setFilter = (k: keyof typeof f, v: string) => setF({ ...f, [k]: v });

  return (
    <div>
      <PageHeader
        title={analytics ? "Analytics" : "Overview"}
        subtitle="Team results from recorded activity. Hover a number for its exact definition."
        actions={
          <div className="inline-flex rounded-lg border border-slate-300 p-0.5 text-sm dark:border-slate-700" role="group" aria-label="Report period">
            {(["day", "week", "month", "custom"] as const).map((p) => (
              <button key={p} onClick={() => setPeriod(p)}
                className={`focus-ring rounded-md px-2.5 py-1 capitalize ${period === p ? "bg-brand-600 text-white" : ""}`}>
                {p === "day" ? "Daily" : p === "week" ? "Weekly" : p === "month" ? "Monthly" : "Custom"}
              </button>
            ))}
          </div>
        }
      />
      <Card className="mb-4">
        <div className="grid gap-2 sm:grid-cols-4 lg:grid-cols-8">
          {period === "custom" && (
            <>
              <Input type="date" aria-label="From" value={start} onChange={(e) => setStart(e.target.value)} />
              <Input type="date" aria-label="To" value={end} onChange={(e) => setEnd(e.target.value)} />
            </>
          )}
          <Select aria-label="Candidate" value={f.candidate_id} onChange={(e) => setFilter("candidate_id", e.target.value)}>
            <option value="">All candidates</option>
            {candidates.map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}
          </Select>
          <Select aria-label="Bidder" value={f.bidder_id} onChange={(e) => setFilter("bidder_id", e.target.value)}>
            <option value="">All bidders</option>
            {team.members.filter((m) => m.role === "bidder").map((m) => <option key={m.user_id} value={m.user_id}>{m.display_name}</option>)}
          </Select>
          <Select aria-label="Source" value={f.source_kind} onChange={(e) => setFilter("source_kind", e.target.value)}>
            <option value="">All sources</option>
            {["greenhouse", "lever", "ashby", "rss", "manual", "external"].map((s) => <option key={s} value={s}>{s}</option>)}
          </Select>
          <Select aria-label="Role family" value={f.role_family} onChange={(e) => setFilter("role_family", e.target.value)}>
            <option value="">All role families</option>
            {(d?.role_families ?? ["backend", "frontend", "fullstack", "ml_ai", "data", "devops_platform", "mobile", "security", "qa", "management", "software_other"]).map((r) => (
              <option key={r} value={r}>{r.replace("_", " ")}</option>
            ))}
          </Select>
          <Select aria-label="Application status" value={f.status} onChange={(e) => setFilter("status", e.target.value)}>
            <option value="">All statuses</option>
            {Object.entries(APPLICATION_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </Select>
          <Input type="number" aria-label="Minimum quality" placeholder="Min quality" value={f.min_quality} onChange={(e) => setFilter("min_quality", e.target.value)} />
          <Input type="number" aria-label="Minimum match" placeholder="Min match" value={f.min_match} onChange={(e) => setFilter("min_match", e.target.value)} />
          {filtered && <Button size="sm" onClick={() => { setF({ candidate_id: "", bidder_id: "", source_kind: "", role_family: "", status: "", min_quality: "", min_match: "" }); setPeriod("week"); }}>Clear</Button>}
        </div>
      </Card>
      {q.isLoading ? <Loading /> : q.error || !d ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : (
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5" data-testid="kpis">
            {KPIS.map(([k, label]) => <Kpi key={k} label={label} metric={d.kpis[k]} testId={`kpi-${k}`} />)}
          </div>
          <Card title="Bidder performance" action={<span className="text-xs text-slate-500">Balanced score: quality, volume, timeliness, outcomes, compliance</span>}>
            {d.bidders.length === 0 ? <Empty title="No bidders yet"><Link to="/team" className="text-brand-600">Add team members</Link></Empty> : (
              <Table head={["Bidder", "Candidates", "Open", "Completed", "Verified", "In review", "Quality", "Avg completion", "Responses", "Interviews", "Response rate", "Score"]}>
                {d.bidders.map((b) => (
                  <tr key={b.bidder_id}>
                    <td className="px-3 py-2 font-medium">{b.name}</td>
                    <td className="px-3 py-2">{b.assigned_candidates}</td>
                    <td className="px-3 py-2">{b.assigned_opportunities}</td>
                    <td className="px-3 py-2">{b.completed_applications}</td>
                    <td className="px-3 py-2">{b.verified_submissions}<span className="text-xs text-slate-400"> / {b.daily_target}/day</span></td>
                    <td className="px-3 py-2">{b.awaiting_review}</td>
                    <td className="px-3 py-2">{num(b.quality_score)}</td>
                    <td className="px-3 py-2">{b.avg_completion_hours == null ? "—" : `${b.avg_completion_hours}h`}</td>
                    <td className="px-3 py-2">{b.recruiter_responses}</td>
                    <td className="px-3 py-2">{b.interviews}</td>
                    <td className="px-3 py-2" title={`${b.cohort_size} submissions old enough to count`}>{pct(b.response_rate)}</td>
                    <td className="px-3 py-2 font-semibold" title={Object.entries(b.performance.components).map(([k, c]) => `${k}: ${c.score ?? "n/a"} (${c.why})`).join("\n")}>
                      {num(b.performance.score)}
                    </td>
                  </tr>
                ))}
              </Table>
            )}
          </Card>
          <Card title="Candidate performance">
            <Table head={["Candidate", "Bidders", "Readiness", "Qualified jobs", "Submitted", "Responses", "Interviews", "Offers", "Pipeline"]}>
              {d.candidates.map((c) => (
                <tr key={c.candidate_id}>
                  <td className="px-3 py-2"><span className="font-medium">{c.label}</span> <span className="text-xs text-slate-400">{c.internal_ref}</span>
                    {c.authorization_status !== "authorized" && <span className="ml-1 text-xs text-amber-600">({c.authorization_status})</span>}</td>
                  <td className="px-3 py-2 text-xs">{c.assigned_bidders.join(", ") || "—"}</td>
                  <td className="px-3 py-2">{c.readiness}%</td>
                  <td className="px-3 py-2">{c.qualified_opportunities}</td>
                  <td className="px-3 py-2">{c.applications_submitted}</td>
                  <td className="px-3 py-2">{c.recruiter_responses}</td>
                  <td className="px-3 py-2">{c.interviews}</td>
                  <td className="px-3 py-2">{c.offers}</td>
                  <td className="px-3 py-2 text-xs">{Object.entries(c.pipeline).map(([k, v]) => `${APPLICATION_LABELS[k] ?? k} ${v}`).join(" · ") || "—"}</td>
                </tr>
              ))}
            </Table>
          </Card>
          <div className="grid gap-4 lg:grid-cols-2">
            <Card title="Verified submissions per day">
              {series.length === 0 ? <p className="text-sm text-slate-500">No verified submissions in this period.</p> : (
                <div className="flex h-40 items-end gap-1" role="img" aria-label="Submissions per day">
                  {series.map((s) => (
                    <div key={s.date} className="flex flex-1 flex-col items-center gap-1" title={`${s.date}: ${s.count}`}>
                      <div className="w-full rounded-t bg-brand-500" style={{ height: `${(s.count / max) * 100}%` }} />
                      <span className="text-[10px] text-slate-400">{s.date.slice(5)}</span>
                    </div>
                  ))}
                </div>
              )}
            </Card>
            <Card title="Results by source, employer and resume version">
              {(["by_source", "by_resume_version", "by_employer"] as const).map((k) => (d.breakdowns[k] ?? []).length > 0 && (
                <div key={k} className="mb-2">
                  <div className="text-xs font-medium text-slate-500">{k.replace("by_", "By ").replace("_", " ")}</div>
                  <ul className="text-sm">
                    {d.breakdowns[k].slice(0, 5).map((r) => (
                      <li key={r.key} className="flex justify-between gap-2"><span className="truncate">{r.key}</span>
                        <span className="text-slate-500">{r.submitted} sent · {pct(r.response_rate)} response (n={r.cohort})</span></li>
                    ))}
                  </ul>
                </div>
              ))}
              {Object.values(d.breakdowns).every((v) => v.length === 0) && <p className="text-sm text-slate-500">Appears once applications are submitted.</p>}
            </Card>
          </div>
          <p className="text-xs text-slate-500">
            Response and interview rates only count submissions old enough to have had a reply (cohort), so recent work is not
            counted as unanswered. Demo data is excluded.
          </p>
        </div>
      )}
    </div>
  );
}
