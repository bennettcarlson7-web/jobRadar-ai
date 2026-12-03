import { useState } from "react";
import { Link } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, qs } from "../services/api";
import { relativeTime } from "../services/format";
import type { Assignment } from "../types/team";
import { useTeam } from "../hooks/useTeam";
import { useCandidate } from "../hooks/useCandidate";
import { ASSIGNMENT_LABELS, StatusBadge, Table } from "../components/teamUi";
import { Button, Empty, ErrorState, InlineError, Loading, PageHeader, Select } from "../components/ui";
import { scoreTone } from "../components/badges";

/** Managers: the whole opportunity pool with assignment controls. Bidders: opportunities they can claim. */
export function AssignmentsPage({ bidderView = false }: { bidderView?: boolean }) {
  const team = useTeam();
  const qc = useQueryClient();
  const { candidates } = useCandidate();
  const [status, setStatus] = useState(bidderView ? "unassigned" : "unassigned,assigned,claimed,in_progress,awaiting_review,ready_to_apply");
  const [candidate, setCandidate] = useState("");
  const [bidder, setBidder] = useState("");
  const q = useQuery({
    queryKey: ["assignments", status, candidate, bidder],
    queryFn: () => api.get<{ items: Assignment[]; counts: Record<string, number> | null }>(
      `/work/assignments${qs({ status, candidate_id: candidate, bidder_id: bidder })}`),
  });
  const done = () => qc.invalidateQueries({ queryKey: ["assignments"] });
  const act = useMutation({ mutationFn: (fn: () => Promise<unknown>) => fn(), onSuccess: done });
  const refresh = useMutation({
    mutationFn: () => api.post<{ pooled: number; auto_assigned: number }>("/work/assignments/refresh"),
    onSuccess: done,
  });
  const bidders = team.members.filter((m) => m.role === "bidder" && m.active);

  return (
    <div>
      <PageHeader
        title={bidderView ? "My opportunities" : "Assignments"}
        subtitle={bidderView
          ? "Unclaimed opportunities for your candidates. Claiming is first come, first served."
          : "The team's work pool: one entry per candidate and job. Assign, reassign or drop."}
        actions={!bidderView && (
          <Button variant="primary" busy={refresh.isPending} onClick={() => refresh.mutate()}>
            Refresh pool and auto-assign
          </Button>
        )}
      />
      {refresh.data && (
        <p className="mb-3 text-sm text-slate-600" role="status">
          Added {refresh.data.pooled} to the pool, auto-assigned {refresh.data.auto_assigned}.
        </p>
      )}
      {q.data?.counts && (
        <div className="mb-3 flex flex-wrap gap-2 text-xs">
          {Object.entries(q.data.counts).map(([k, v]) => (
            <span key={k} className="rounded-md bg-slate-100 px-2 py-1 dark:bg-slate-800">{ASSIGNMENT_LABELS[k] ?? k}: {v}</span>
          ))}
        </div>
      )}
      <div className="mb-3 grid gap-2 sm:grid-cols-3">
        <Select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)}>
          {bidderView ? (
            <>
              <option value="unassigned">Available to claim</option>
              <option value="assigned,claimed,in_progress,awaiting_review,ready_to_apply">My open work</option>
              <option value="completed">Completed</option>
            </>
          ) : (
            <>
              <option value="unassigned,assigned,claimed,in_progress,awaiting_review,ready_to_apply">All open</option>
              {Object.entries(ASSIGNMENT_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </>
          )}
        </Select>
        <Select aria-label="Candidate" value={candidate} onChange={(e) => setCandidate(e.target.value)}>
          <option value="">All candidates</option>
          {candidates.map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}
        </Select>
        {!bidderView && (
          <Select aria-label="Bidder" value={bidder} onChange={(e) => setBidder(e.target.value)}>
            <option value="">All bidders</option>
            {bidders.map((b) => <option key={b.user_id} value={b.user_id}>{b.display_name}</option>)}
          </Select>
        )}
      </div>
      <InlineError error={act.error ?? refresh.error} />
      {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} /> : !q.data?.items.length ? (
        <Empty title="Nothing here">{bidderView ? "No unclaimed opportunities for your candidates right now." : "Refresh the pool to add new qualifying matches."}</Empty>
      ) : (
        <Table head={["Job", "Candidate", "Published", "Fit", "Priority", "Status", bidderView ? "" : "Bidder", ""]}>
          {q.data.items.map((a) => (
            <tr key={a.id} data-testid="assignment-row">
              <td className="px-3 py-2">
                <Link to={`/jobs/${a.posting_id}`} className="font-medium text-slate-900 hover:underline dark:text-white">{a.title}</Link>
                <div className="text-xs text-slate-500">{a.company}</div>
              </td>
              <td className="px-3 py-2">{a.candidate?.label}<div className="text-xs text-slate-400">{a.candidate?.internal_ref}</div></td>
              <td className="whitespace-nowrap px-3 py-2 text-xs">{relativeTime(a.published_at ?? a.first_seen_at)}</td>
              <td className={`px-3 py-2 font-semibold ${scoreTone(a.fit_score)}`}>{a.fit_score == null ? "—" : Math.round(a.fit_score)}</td>
              <td className="px-3 py-2 text-xs">{a.priority_label?.replace("_", " ") ?? "—"}</td>
              <td className="px-3 py-2"><StatusBadge status={a.status} kind="assignment" /></td>
              {!bidderView && (
                <td className="px-3 py-2">
                  <Select
                    aria-label={`Bidder for ${a.title}`}
                    value={a.bidder_id ?? ""}
                    disabled={!["unassigned", "assigned", "claimed", "in_progress", "awaiting_review", "ready_to_apply"].includes(a.status)}
                    onChange={(e) => e.target.value && act.mutate(() => api.post(`/work/assignments/${a.id}/assign`, { bidder_id: Number(e.target.value) }))}
                  >
                    <option value="">Unassigned</option>
                    {bidders.map((b) => <option key={b.user_id} value={b.user_id}>{b.display_name}</option>)}
                  </Select>
                </td>
              )}
              <td className="whitespace-nowrap px-3 py-2 text-right">
                {a.status === "unassigned" && bidderView && (
                  <Button size="sm" variant="primary" onClick={() => act.mutate(() => api.post(`/work/assignments/${a.id}/claim`))}>Claim</Button>
                )}
                {bidderView && a.status !== "unassigned" && (
                  <Link className="text-xs text-brand-600 hover:underline" to={`/workspace?assignment=${a.id}`}>Open</Link>
                )}
                {!bidderView && ["unassigned", "assigned", "claimed"].includes(a.status) && (
                  <Button size="sm" variant="ghost" onClick={() => {
                    const reason = window.prompt("Drop this opportunity from the pool? Reason:");
                    if (reason && reason.trim().length >= 3)
                      act.mutate(() => api.post(`/work/assignments/${a.id}/release`, { reason: reason.trim(), drop: true }));
                  }}>Drop</Button>
                )}
              </td>
            </tr>
          ))}
        </Table>
      )}
    </div>
  );
}
