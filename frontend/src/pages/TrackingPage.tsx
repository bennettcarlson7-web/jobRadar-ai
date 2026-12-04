import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { api, qs } from "../services/api";
import { formatDateTime, relativeTime } from "../services/format";
import { useTeam } from "../hooks/useTeam";
import { useLive } from "../hooks/useLive";
import { eventLabel, type BidderPerf, type Dashboard, type FeedEvent, type Rate, type TrackedRow } from "../types/tracking";
import { KANBAN, STATUS_LABELS, StatusBadge, Table, phaseOf } from "../components/teamUi";
import { ApplicationTimeline } from "../features/ApplicationTimeline";
import { Badge, Card, Empty, ErrorState, Input, Loading, PageHeader, Select, cx } from "../components/ui";

export function rateText(r: Rate | undefined): string {
  if (!r || r.value == null) return "—";
  return `${Math.round(r.value * 100)}%`;
}

function Tile({ label, value, hint, testId }: { label: string; value: string | number; hint?: string | null; testId: string }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-slate-900" title={hint ?? undefined}>
      <div className="text-xs text-slate-500">{label}</div>
      <div className="mt-1 text-2xl font-semibold text-slate-900 dark:text-white" data-testid={testId}>{value}</div>
      {hint && <div className="text-[11px] text-slate-400">{hint}</div>}
    </div>
  );
}

/** Live application tracker for managers and reviewers: KPIs, filters, live activity, integration health,
 * the application table/Kanban with timelines, and bidder performance. Updates without a page refresh. */
export function TrackingPage() {
  const team = useTeam();
  const [params, setParams] = useSearchParams();
  const view = params.get("view") === "board" ? "board" : "table";
  const [f, setF] = useState({ days: "30", candidate_id: "", bidder_id: "", employer: "", source: "", stage: "", q: "" });
  const filters = { days: f.days, candidate_id: f.candidate_id, bidder_id: f.bidder_id, employer: f.employer, source: f.source, stage: f.stage };
  const dash = useQuery({ queryKey: ["tracking-dashboard", filters], queryFn: () => api.get<Dashboard>(`/tracking/dashboard${qs(filters)}`) });
  const rows = useQuery({ queryKey: ["tracking-rows", filters, f.q], queryFn: () => api.get<{ total: number; items: TrackedRow[] }>(`/tracking/applications${qs({ ...filters, days: "3650", q: f.q })}`) });
  const bidders = useQuery({ queryKey: ["tracking-bidders", f.days, f.candidate_id], queryFn: () => api.get<BidderPerf[]>(`/tracking/bidders${qs({ days: f.days, candidate_id: f.candidate_id })}`) });
  const cands = useQuery({ queryKey: ["tracking-candidates"], queryFn: () => api.get<{ id: number; label: string }[]>("/tracking/candidates") });
  const { events, live, fresh } = useLive({ invalidate: [["tracking-dashboard"], ["tracking-rows"], ["tracking-bidders"], ["timeline"]] });
  const openId = Number(params.get("application")) || null;
  const setOpen = (id: number | null) => {
    const n = new URLSearchParams(params);
    if (id) n.set("application", String(id)); else n.delete("application");
    setParams(n, { replace: true });
  };
  const k = dash.data?.kpis;
  const health = dash.data?.health;
  const set = (key: keyof typeof f, v: string) => setF({ ...f, [key]: v });

  return (
    <div>
      <PageHeader
        title="Live application tracker"
        subtitle={<>Every submitted application, its latest employer activity and what needs doing next.{" "}
          <span className="inline-flex items-center gap-1 text-xs"><span className="h-2 w-2 animate-pulse rounded-full bg-emerald-500" aria-hidden />live</span></>}
      />
      <div className="mb-3 grid gap-2 sm:grid-cols-3 lg:grid-cols-7" aria-label="Filters">
        <Select aria-label="Date range" value={f.days} onChange={(e) => set("days", e.target.value)}>
          <option value="1">Today</option><option value="7">Last 7 days</option><option value="30">Last 30 days</option>
          <option value="90">Last 90 days</option><option value="365">Last 12 months</option>
        </Select>
        <Select aria-label="Candidate" value={f.candidate_id} onChange={(e) => set("candidate_id", e.target.value)}>
          <option value="">All candidates</option>
          {(cands.data ?? []).map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}
        </Select>
        <Select aria-label="Bidder" value={f.bidder_id} onChange={(e) => set("bidder_id", e.target.value)}>
          <option value="">All bidders</option>
          {team.members.filter((m) => m.role === "bidder").map((m) => <option key={m.user_id} value={m.user_id}>{m.display_name}</option>)}
        </Select>
        <Input aria-label="Employer" placeholder="Employer" value={f.employer} onChange={(e) => set("employer", e.target.value)} />
        <Select aria-label="Job source" value={f.source} onChange={(e) => set("source", e.target.value)}>
          <option value="">All sources</option><option value="external">Outside JobRadar</option><option value="jobradar">JobRadar</option>
          <option value="greenhouse">Greenhouse</option><option value="lever">Lever</option><option value="ashby">Ashby</option>
          <option value="workday">Workday</option><option value="smartrecruiters">SmartRecruiters</option>
        </Select>
        <Select aria-label="Stage" value={f.stage} onChange={(e) => set("stage", e.target.value)}>
          <option value="">All stages</option>
          {Object.entries(STATUS_LABELS).map(([key, v]) => <option key={key} value={key}>{v}</option>)}
        </Select>
        <Input aria-label="Search applications" placeholder="Search title, employer, ref" value={f.q} onChange={(e) => set("q", e.target.value)} />
      </div>

      {dash.isLoading ? <Loading /> : dash.error ? <ErrorState error={dash.error} /> : k && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-6" data-testid="tracking-kpis">
          <Tile testId="trk-active_candidates" label="Active candidate profiles" value={k.active_candidates} />
          <Tile testId="trk-active_bidders" label="Active bidders" value={k.active_bidders} />
          <Tile testId="trk-submitted_today" label="Submitted today" value={k.submitted_today} />
          <Tile testId="trk-submitted_week" label="Submitted this week" value={k.submitted_this_week} />
          <Tile testId="trk-confirmed" label="Confirmed applications" value={k.confirmed} />
          <Tile testId="trk-responses" label="Recruiter responses" value={k.recruiter_responses} />
          <Tile testId="trk-interviews" label="Upcoming interviews" value={k.upcoming_interviews} hint="Next 14 days" />
          <Tile testId="trk-assessments" label="Pending assessments" value={k.pending_assessments} />
          <Tile testId="trk-offers" label="Offers received" value={k.offers} />
          <Tile testId="trk-rejections" label="Rejections" value={k.rejections} />
          <Tile testId="trk-response_time" label="Average response time" value={k.avg_response_hours == null ? "—" : `${Math.round(k.avg_response_hours)}h`} />
          <Tile testId="trk-interview_conversion" label="Interview conversion" value={rateText(k.interview_conversion)}
            hint={k.interview_conversion.note ?? `n = ${k.interview_conversion.n}`} />
        </div>
      )}

      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <div className="mb-2 flex items-center justify-between">
            <h2 className="text-sm font-semibold">Applications {rows.data ? `(${rows.data.total})` : ""}</h2>
            <div className="inline-flex rounded-lg border border-slate-300 p-0.5 text-sm dark:border-slate-700" role="group" aria-label="View">
              {(["table", "board"] as const).map((v) => (
                <button key={v} className={cx("focus-ring rounded-md px-2.5 py-1", view === v && "bg-brand-600 text-white")}
                  onClick={() => { const n = new URLSearchParams(params); n.set("view", v); setParams(n, { replace: true }); }}>
                  {v === "board" ? "Kanban" : "Table"}
                </button>
              ))}
            </div>
          </div>
          {rows.isLoading ? <Loading /> : !rows.data?.items.length ? <Empty title="No applications match">Change the filters or record a submission.</Empty>
            : view === "table" ? <TrackedTable rows={rows.data.items} onOpen={setOpen} />
            : <TrackedBoard rows={rows.data.items} onOpen={setOpen} />}
        </div>
        <div className="space-y-4">
          <Card title="Live activity">
            <ul className="max-h-[420px] space-y-2 overflow-y-auto text-sm" data-testid="live-feed" aria-live="polite">
              {events.length === 0 && <li className="text-slate-500">No activity yet.</li>}
              {events.map((e) => <FeedItem key={e.id} e={e} fresh={fresh.has(e.id)} onOpen={() => setOpen(e.application_id)} />)}
            </ul>
          </Card>
          <Card title="Mailbox sync and integration health">
            <p className="text-sm">
              Last sync: {live?.last_sync_at ?? health?.last_sync_at ? relativeTime((live?.last_sync_at ?? health?.last_sync_at) as string) : "no mailbox connected yet"}
              {" "}<Badge tone={(live?.healthy ?? health?.healthy) ? "green" : "amber"}>{(live?.healthy ?? health?.healthy) ? "Healthy" : "Needs attention"}</Badge>
            </p>
            <ul className="mt-2 space-y-1 text-xs" data-testid="integration-health">
              {(health?.connections ?? []).map((c) => (
                <li key={c.id}>
                  <Link className="hover:underline" to={`/candidates/${c.candidate_id}/tracking`}>{c.candidate}</Link> · {c.provider} {c.email} ·{" "}
                  <Badge tone={c.status === "active" ? "green" : c.status === "revoked" ? "slate" : "red"}>{c.status.replace("_", " ")}</Badge>
                  {c.last_error && c.status !== "active" ? ` · ${c.last_error}` : ""}
                </li>
              ))}
              {health && health.queue.dead > 0 && <li className="text-red-600">{health.queue.dead} event(s) failed permanently; check the server log.</li>}
              {health && <li className="text-slate-500">Queue: {health.queue.pending} waiting</li>}
            </ul>
            {dash.data && (
              <p className="mt-2 text-xs">
                <Link className="text-brand-600 hover:underline" to="/actions">Action center: {live?.counts.open_tasks ?? dash.data.counts.open_tasks} open tasks, {live?.counts.open_reviews ?? dash.data.counts.open_reviews} emails to review</Link>
              </p>
            )}
          </Card>
        </div>
      </div>

      <h2 className="mb-2 mt-6 text-sm font-semibold">Bidder performance</h2>
      {bidders.data && bidders.data.length > 0 ? (
        <Table head={["Bidder", "Verified submissions", "Qualified", "Per day", "Prep quality", "Responses", "Response rate", "Interview conv.", "Median hrs to submit", "Rework / corrections", "Duplicates prevented"]}>
          {bidders.data.map((b) => (
            <tr key={b.user_id} data-testid="bidder-perf-row">
              <td className="px-3 py-2 font-medium">{b.name}</td>
              <td className="px-3 py-2">{b.verified_submissions}</td>
              <td className="px-3 py-2">{b.qualified_applications}</td>
              <td className="px-3 py-2">{b.applications_per_day}</td>
              <td className="px-3 py-2">{b.preparation_quality ?? "—"}</td>
              <td className="px-3 py-2">{b.recruiter_responses}</td>
              <td className="px-3 py-2" title={b.response_rate.note ?? undefined}>{rateText(b.response_rate)}</td>
              <td className="px-3 py-2" title={b.interview_conversion.note ?? undefined}>{rateText(b.interview_conversion)}</td>
              <td className="px-3 py-2">{b.median_hours_to_submit ?? "—"}</td>
              <td className="px-3 py-2">{b.rework} / {b.corrections}</td>
              <td className="px-3 py-2">{b.duplicates_prevented}</td>
            </tr>
          ))}
        </Table>
      ) : <p className="text-sm text-slate-500">No bidders yet.</p>}
      <p className="mt-1 text-xs text-slate-500">Submissions count only with a confirmed submission record; opening an employer page or repeated confirmation emails never count. Rates use applications at least two weeks old.</p>

      {openId && <TimelineDrawer id={openId} onClose={() => setOpen(null)} />}
    </div>
  );
}

export function FeedItem({ e, fresh, onOpen }: { e: FeedEvent; fresh?: boolean; onOpen?: () => void }) {
  return (
    <li className={cx("rounded-md p-1.5 transition-colors", fresh && "bg-emerald-50 dark:bg-emerald-950")} data-testid="feed-item">
      <button className="focus-ring w-full text-left" onClick={onOpen}>
        <div className="flex items-center justify-between gap-2 text-xs text-slate-500">
          <span>{formatDateTime(e.occurred_at)}</span>
          <span>{e.source.startsWith("email") ? "✉ email" : e.actor ?? ""}</span>
        </div>
        <div><span className="font-medium">{e.candidate}</span> · {eventLabel(e.event_type)}
          {e.effect === "applied" && e.from !== e.to ? <> → <span className="font-medium">{STATUS_LABELS[e.to] ?? e.to}</span></> : null}
          {e.effect === "superseded" && <Badge tone="amber">superseded</Badge>}</div>
        <div className="text-xs text-slate-500">{e.job_title} at {e.company_name}</div>
      </button>
    </li>
  );
}

export function TrackedTable({ rows, onOpen, hideCandidate }: { rows: TrackedRow[]; onOpen: (id: number) => void; hideCandidate?: boolean }) {
  return (
    <Table head={["Job", ...(hideCandidate ? [] : ["Candidate"]), "Bidder", "Status", "Submitted", "Latest activity", "Next action"]}>
      {rows.map((r) => (
        <tr key={r.id} className="cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-900" onClick={() => onOpen(r.id)} data-testid="tracked-row">
          <td className="px-3 py-2"><div className="font-medium">{r.job_title}</div><div className="text-xs text-slate-500">{r.company_name}{r.origin === "external" ? " · outside JobRadar" : ""}{r.requisition_id ? ` · ${r.requisition_id}` : ""}</div></td>
          {!hideCandidate && <td className="px-3 py-2">{r.candidate}</td>}
          <td className="px-3 py-2">{r.bidder ?? "—"}</td>
          <td className="px-3 py-2"><StatusBadge status={phaseOf(r)} />{r.has_confirmation && <span className="ml-1 text-xs text-emerald-600" title="Employer confirmation on file">✓</span>}</td>
          <td className="whitespace-nowrap px-3 py-2 text-xs">{r.applied_at ? formatDateTime(r.applied_at) : "—"}</td>
          <td className="whitespace-nowrap px-3 py-2 text-xs">{r.last_activity_at ? relativeTime(r.last_activity_at) : "—"}</td>
          <td className="px-3 py-2 text-xs">{r.next_interview_at ? `Interview ${formatDateTime(r.next_interview_at)}` : r.next_action ?? "—"}</td>
        </tr>
      ))}
    </Table>
  );
}

export function TrackedBoard({ rows, onOpen }: { rows: TrackedRow[]; onOpen: (id: number) => void }) {
  return (
    <div className="flex gap-3 overflow-x-auto pb-2" data-testid="tracking-kanban">
      {KANBAN.map((col) => {
        const cards = rows.filter((r) => col.statuses.includes(phaseOf(r)));
        return (
          <div key={col.title} className="w-56 shrink-0 rounded-xl bg-slate-100 p-2 dark:bg-slate-900">
            <h3 className="mb-2 px-1 text-xs font-semibold uppercase tracking-wide text-slate-500">{col.title} ({cards.length})</h3>
            <div className="space-y-2">
              {cards.map((r) => (
                <button key={r.id} onClick={() => onOpen(r.id)} className="focus-ring w-full rounded-lg bg-white p-2 text-left text-sm shadow-sm dark:bg-slate-950">
                  <div className="font-medium">{r.job_title}</div>
                  <div className="text-xs text-slate-500">{r.company_name}</div>
                  <div className="mt-1 flex flex-wrap gap-1 text-xs"><Badge>{r.candidate}</Badge><StatusBadge status={phaseOf(r)} /></div>
                </button>
              ))}
            </div>
          </div>
        );
      })}
    </div>
  );
}

export function TimelineDrawer({ id, onClose }: { id: number; onClose: () => void }) {
  const q = useQuery({ queryKey: ["timeline-head", id], queryFn: () => api.get<{ application: { job_title: string; company_name: string; candidate: string | null } }>(`/tracking/applications/${id}`) });
  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-black/30" onClick={onClose}>
      <aside className="h-full w-full max-w-xl overflow-y-auto bg-white p-4 shadow-xl dark:bg-slate-950" onClick={(e) => e.stopPropagation()} aria-label="Application timeline">
        <div className="mb-2 flex items-start justify-between gap-2">
          <div>
            <h2 className="text-lg font-semibold">{q.data?.application.job_title ?? "Application"}</h2>
            <p className="text-sm text-slate-500">{q.data ? `${q.data.application.company_name} · ${q.data.application.candidate}` : ""}</p>
          </div>
          <button className="focus-ring rounded px-2 text-slate-500" onClick={onClose} aria-label="Close">✕</button>
        </div>
        <ApplicationTimeline id={id} />
      </aside>
    </div>
  );
}
