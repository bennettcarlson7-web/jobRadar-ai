import { Link } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";
import { formatDateTime } from "../services/format";
import type { Assignment, BidderRow, InAppNotification } from "../types/team";
import { useTeam } from "../hooks/useTeam";
import { ASSIGNMENT_LABELS, StatusBadge, Table, num, pct } from "../components/teamUi";
import { Button, Card, Empty, ErrorState, Loading, PageHeader } from "../components/ui";
import { DashboardPage } from "./DashboardPage";

interface InterviewRow {
  id: number;
  scheduled_at: string;
  kind: string;
  notes: string | null;
  application_id: number;
  job_title: string;
  company_name: string;
  candidate_label: string | null;
  status: string;
}

export function InterviewsPage() {
  const q = useQuery({ queryKey: ["interviews"], queryFn: () => api.get<InterviewRow[]>("/work/interviews") });
  return (
    <div>
      <PageHeader title="Interviews" subtitle="Upcoming interviews for the candidates you can see." />
      {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} /> : !q.data?.length ? (
        <Empty title="No upcoming interviews">Add one from an application once it has been submitted.</Empty>
      ) : (
        <Table head={["When", "Candidate", "Job", "Type", "Status"]}>
          {q.data.map((i) => (
            <tr key={i.id}>
              <td className="whitespace-nowrap px-3 py-2">{formatDateTime(i.scheduled_at)}</td>
              <td className="px-3 py-2">{i.candidate_label}</td>
              <td className="px-3 py-2"><Link className="hover:underline" to={`/applications?application=${i.application_id}&view=table`}>{i.job_title}</Link><div className="text-xs text-slate-500">{i.company_name}</div></td>
              <td className="px-3 py-2">{i.kind}</td>
              <td className="px-3 py-2"><StatusBadge status={i.status} /></td>
            </tr>
          ))}
        </Table>
      )}
    </div>
  );
}

export function PerformancePage() {
  const q = useQuery({ queryKey: ["my-performance"], queryFn: () => api.get<{ range_days: number; me: BidderRow | null }>("/work/performance/me") });
  const me = q.data?.me;
  return (
    <div>
      <PageHeader title="My performance" subtitle="Last 30 days. Quality and outcomes count as much as volume." />
      {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} /> : !me ? <Empty title="No data yet" /> : (
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            {[
              ["Verified submissions", String(me.verified_submissions)],
              ["Average quality", num(me.quality_score)],
              ["Response rate", pct(me.response_rate)],
              ["Balanced score", num(me.performance.score)],
            ].map(([k, v]) => (
              <div key={k} className="rounded-xl border border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-slate-900">
                <div className="text-xs text-slate-500">{k}</div>
                <div className="mt-1 text-2xl font-semibold" data-testid={`perf-${k}`}>{v}</div>
              </div>
            ))}
          </div>
          <Card title="How your score is built">
            <ul className="space-y-1 text-sm">
              {Object.entries(me.performance.components).map(([k, c]) => (
                <li key={k}><span className="font-medium capitalize">{k}</span> ({me.performance.weights[k]}%): {c.score == null ? "not enough data" : Math.round(c.score)} · {c.why}</li>
              ))}
            </ul>
            <p className="mt-2 text-xs text-slate-500">{me.performance.note}. Duplicate attempts and rework lower compliance.</p>
          </Card>
        </div>
      )}
    </div>
  );
}

/** Daily operations: the work pool at a glance, then the selected candidate's dashboard. */
export function OperationsPage() {
  const team = useTeam();
  const qc = useQueryClient();
  const pool = useQuery({
    queryKey: ["assignments", "ops"],
    queryFn: () => api.get<{ items: Assignment[]; counts: Record<string, number> | null }>("/work/assignments?status=unassigned&limit=1"),
    enabled: team.isManager,
  });
  const refresh = useMutation({
    mutationFn: () => api.post<{ pooled: number; auto_assigned: number }>("/work/assignments/refresh"),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["assignments"] }),
  });
  return (
    <div>
      {team.isManager && (
        <Card className="mb-4" title="Team work pool" action={
          <Button size="sm" variant="primary" busy={refresh.isPending} onClick={() => refresh.mutate()}>Refresh pool and auto-assign</Button>}>
          <div className="flex flex-wrap gap-2 text-sm">
            {Object.entries(pool.data?.counts ?? {}).map(([k, v]) => (
              <Link key={k} to="/assignments" className="rounded-md bg-slate-100 px-2 py-1 hover:bg-slate-200 dark:bg-slate-800">{ASSIGNMENT_LABELS[k] ?? k}: <b>{v}</b></Link>
            ))}
            {!Object.keys(pool.data?.counts ?? {}).length && <span className="text-slate-500">The pool is empty. Refresh to add qualifying matches.</span>}
          </div>
          {refresh.data && <p className="mt-2 text-xs text-slate-500">Added {refresh.data.pooled}, auto-assigned {refresh.data.auto_assigned}.</p>}
        </Card>
      )}
      <DashboardPage />
    </div>
  );
}

/** In-app notifications for the signed-in team member. */
export function TeamInbox() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["team-notifications"], queryFn: () => api.get<{ unread: number; items: InAppNotification[] }>("/team/notifications") });
  const readAll = useMutation({
    mutationFn: () => api.post("/team/notifications/read-all"),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["team-notifications"] }); qc.invalidateQueries({ queryKey: ["team-me"] }); },
  });
  const items = q.data?.items ?? [];
  return (
    <Card title={`Team notifications${q.data?.unread ? ` (${q.data.unread} unread)` : ""}`} className="mb-4"
      action={q.data?.unread ? <Button size="sm" onClick={() => readAll.mutate()}>Mark all read</Button> : null}>
      {q.isLoading ? <Loading /> : items.length === 0 ? <p className="text-sm text-slate-500">No notifications.</p> : (
        <ul className="divide-y divide-slate-100 text-sm dark:divide-slate-800" data-testid="team-inbox">
          {items.slice(0, 50).map((n) => (
            <li key={n.id} className="flex items-start justify-between gap-3 py-2">
              <div className={n.read_at ? "text-slate-500" : ""}>
                {n.link ? <Link to={n.link} className="font-medium hover:underline">{n.title}</Link> : <span className="font-medium">{n.title}</span>}
                {n.body && <div className="text-xs text-slate-500">{n.body}</div>}
              </div>
              <span className="shrink-0 text-xs text-slate-400">{formatDateTime(n.created_at)}</span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
