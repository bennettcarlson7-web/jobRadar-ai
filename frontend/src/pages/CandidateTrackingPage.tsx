import { useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { api, qs } from "../services/api";
import { useLive } from "../hooks/useLive";
import type { CandidateDetail, TrackedRow } from "../types/tracking";
import { STATUS_LABELS } from "../components/teamUi";
import { MailboxPanel } from "../features/MailboxPanel";
import { Badge, Card, Empty, ErrorState, Input, Loading, PageHeader, Select, cx } from "../components/ui";
import { FeedItem, TimelineDrawer, TrackedBoard, TrackedTable, rateText } from "./TrackingPage";

/** One candidate's applications, never mixed with anyone else's: metrics, mailbox health, timeline, and
 * Kanban/table views. A switcher moves between the candidates the viewer may see. */
export function CandidateTrackingPage() {
  const { id } = useParams();
  const cid = Number(id);
  const nav = useNavigate();
  const [params, setParams] = useSearchParams();
  const view = params.get("view") === "board" ? "board" : "table";
  const [search, setSearch] = useState("");
  const [stage, setStage] = useState("");
  const cands = useQuery({ queryKey: ["tracking-candidates"], queryFn: () => api.get<{ id: number; label: string }[]>("/tracking/candidates") });
  const d = useQuery({ queryKey: ["tracking-candidate", cid], queryFn: () => api.get<CandidateDetail>(`/tracking/candidates/${cid}`), enabled: !!cid });
  const rows = useQuery({
    queryKey: ["tracking-rows", "candidate", cid, search, stage],
    queryFn: () => api.get<{ total: number; items: TrackedRow[] }>(`/tracking/applications${qs({ candidate_id: cid, q: search, stage })}`),
    enabled: !!cid,
  });
  const { events, fresh } = useLive({ candidateId: cid, invalidate: [["tracking-candidate", cid], ["tracking-rows"], ["timeline"]] });
  const openId = Number(params.get("application")) || null;
  const setOpen = (x: number | null) => {
    const n = new URLSearchParams(params);
    if (x) n.set("application", String(x)); else n.delete("application");
    setParams(n, { replace: true });
  };
  if (d.isLoading) return <Loading />;
  if (d.error || !d.data) return <ErrorState error={d.error} />;
  const c = d.data;
  const m = c.metrics;
  const tiles: [string, string | number, string?][] = [
    ["Profile readiness", `${c.readiness.score}%`, c.readiness.missing.slice(0, 3).join(", ")],
    ["Applications today", m.applications_today],
    ["Confirmed applications", m.confirmed_total],
    ["Pending responses", m.pending_responses],
    ["Interviews scheduled", m.interviews_scheduled],
    ["Technical assessments", m.technical_assessments],
    ["Offers", m.offers],
    ["Rejections", m.rejections],
    ["Response rate", rateText(m.response_rate), m.response_rate.note ?? undefined],
    ["Interview conversion", rateText(m.interview_conversion), m.interview_conversion.note ?? undefined],
  ];
  return (
    <div>
      <PageHeader
        title={c.candidate.label}
        subtitle={<>{[c.candidate.internal_ref, c.candidate.headline].filter(Boolean).join(" · ")}{" "}
          <Badge tone={c.candidate.authorization_status === "authorized" ? "green" : "amber"}>{c.candidate.authorization_status}</Badge></>}
        actions={
          <Select aria-label="Switch candidate" value={cid} onChange={(e) => nav(`/candidates/${e.target.value}/tracking`)}>
            {(cands.data ?? []).map((x) => <option key={x.id} value={x.id}>{x.label}</option>)}
          </Select>
        }
      />
      <p className="mb-3 text-sm text-slate-500">
        Assigned bidders: {c.bidders.map((b) => b.name).join(", ") || "none"} · <Link className="text-brand-600 hover:underline" to="/profile">Open profile</Link>
      </p>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-5" data-testid="candidate-metrics">
        {tiles.map(([label, value, hint]) => (
          <div key={label} className="rounded-xl border border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-slate-900">
            <div className="text-xs text-slate-500">{label}</div>
            <div className="mt-1 text-xl font-semibold">{value}</div>
            {hint && <div className="truncate text-[11px] text-slate-400" title={hint}>{hint}</div>}
          </div>
        ))}
      </div>
      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <div className="mb-2 flex flex-wrap items-center gap-2">
            <Input aria-label="Search this candidate's applications" placeholder="Search" value={search} onChange={(e) => setSearch(e.target.value)} className="max-w-xs" />
            <Select aria-label="Stage" value={stage} onChange={(e) => setStage(e.target.value)} className="max-w-[12rem]">
              <option value="">All stages</option>
              {Object.entries(STATUS_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </Select>
            <div className="ml-auto inline-flex rounded-lg border border-slate-300 p-0.5 text-sm dark:border-slate-700" role="group" aria-label="View">
              {(["table", "board"] as const).map((v) => (
                <button key={v} className={cx("focus-ring rounded-md px-2.5 py-1", view === v && "bg-brand-600 text-white")}
                  onClick={() => { const n = new URLSearchParams(params); n.set("view", v); setParams(n, { replace: true }); }}>
                  {v === "board" ? "Kanban" : "Table"}
                </button>
              ))}
            </div>
          </div>
          {!rows.data?.items.length ? <Empty title="No applications yet" /> : view === "table"
            ? <TrackedTable rows={rows.data.items} onOpen={setOpen} hideCandidate />
            : <TrackedBoard rows={rows.data.items} onOpen={setOpen} />}
        </div>
        <div>
          <MailboxPanel candidateId={cid} />
          <Card title="Recent timeline">
            <ul className="max-h-96 space-y-2 overflow-y-auto text-sm" data-testid="candidate-feed">
              {(events.length ? events.filter((e) => e.candidate_id === cid) : c.timeline).map((e) => (
                <FeedItem key={e.id} e={e} fresh={fresh.has(e.id)} onOpen={() => setOpen(e.application_id)} />
              ))}
              {c.timeline.length === 0 && events.length === 0 && <li className="text-slate-500">Nothing yet.</li>}
            </ul>
          </Card>
        </div>
      </div>
      {openId && <TimelineDrawer id={openId} onClose={() => setOpen(null)} />}
    </div>
  );
}
