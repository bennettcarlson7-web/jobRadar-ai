import { Link } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";
import type { Alert, Delivery } from "../types/api";
import { useCandidate } from "../hooks/useCandidate";
import { CONFIDENCE_LABELS, formatDateTime, relativeTime } from "../services/format";
import { Badge, Button, Card, Empty, ErrorState, InlineError, Loading, PageHeader, cx } from "../components/ui";
import { TeamInbox } from "./TeamMiscPages";
import { DemoBadge, DiscoveryBadge, EligibilityBadge, FitScore, PriorityBadge } from "../components/badges";

interface AlertList {
  unread: number;
  items: Alert[];
  deliveries: Delivery[];
}

export function NotificationsPage() {
  const qc = useQueryClient();
  const { candidateId, candidate, isLoading } = useCandidate();
  const q = useQuery({
    queryKey: ["alerts", candidateId],
    queryFn: () => api.get<AlertList>(`/candidates/${candidateId}/alerts`),
    enabled: candidateId != null,
  });
  const read = useMutation({ mutationFn: (id: number) => api.post(`/alerts/${id}/read`), onSuccess: () => qc.invalidateQueries({ queryKey: ["alerts"] }) });
  const readAll = useMutation({ mutationFn: () => api.post(`/candidates/${candidateId}/alerts/read-all`), onSuccess: () => qc.invalidateQueries({ queryKey: ["alerts"] }) });
  const retry = useMutation({
    mutationFn: () => api.post<{ requeued: number }>(`/candidates/${candidateId}/notifications/retry-failed`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["alerts"] }),
  });
  const test = useMutation({
    mutationFn: (channel: string) => api.post<{ ok: boolean; error?: string }>(`/candidates/${candidateId}/notifications/test`, { channel }),
  });

  if (isLoading) return <Loading />;
  if (candidateId == null)
    return (
      <div className="space-y-4">
        <PageHeader title="Notifications" />
        <TeamInbox />
      </div>
    );
  return (
    <div className="space-y-4">
      <PageHeader
        title="Notifications"
        subtitle="One alert per vacancy: reposts and duplicates never notify twice."
        actions={q.data && q.data.unread > 0 && <Button onClick={() => readAll.mutate()}>Mark all read ({q.data.unread})</Button>}
      />
      <TeamInbox />
      <h2 className="text-sm font-semibold text-slate-700 dark:text-slate-300">Job alerts for {candidate?.label}</h2>
      {q.isLoading ? (
        <Loading />
      ) : q.error || !q.data ? (
        <ErrorState error={q.error} onRetry={() => q.refetch()} />
      ) : q.data.items.length === 0 ? (
        <Empty title="No alerts yet">
          Alerts appear when a newly published job passes your eligibility and priority thresholds
          (immediate at ≥ {candidate?.alert_min_priority}, digest at ≥ {candidate?.digest_min_priority}).
        </Empty>
      ) : (
        <div className="space-y-2">
          {q.data.items.map((a) => {
            const p = a.payload;
            return (
              <div
                key={a.id}
                className={cx(
                  "flex gap-4 rounded-xl border bg-white p-3 dark:bg-slate-900",
                  a.read_at ? "border-slate-200 dark:border-slate-800" : "border-brand-500",
                )}
              >
                <div className="min-w-0 flex-1 text-sm">
                  <div className="flex flex-wrap items-center gap-2">
                    {!a.read_at && <span className="h-2 w-2 rounded-full bg-brand-600" aria-label="unread" />}
                    <Link className="font-semibold hover:text-brand-600" to={`/jobs/${p.posting_id}`} onClick={() => !a.read_at && read.mutate(a.id)}>
                      {p.title}
                    </Link>
                    <span className="text-slate-500">· {p.company}</span>
                  </div>
                  <div className="mt-0.5 text-xs text-slate-500">
                    {p.location || "Location not stated"} · {p.workplace_type} · {p.salary ?? "salary not published"} · posted{" "}
                    {p.published_at ? `${relativeTime(p.published_at)} (${CONFIDENCE_LABELS[p.published_confidence]})` : `time not provided; first seen ${relativeTime(p.first_seen_at)}`}
                  </div>
                  <div className="mt-1.5 flex flex-wrap gap-1.5">
                    <Badge tone={a.kind === "immediate" ? "green" : "slate"}>{a.kind === "immediate" ? "Immediate" : "Digest"}</Badge>
                    <PriorityBadge value={p.priority_label} />
                    <EligibilityBadge value={p.eligibility} />
                    <DiscoveryBadge value={p.discovery_class} />
                    {p.is_demo && <DemoBadge />}
                  </div>
                  {p.matching_skills.length > 0 && <div className="mt-1 text-xs">Matching: {p.matching_skills.join(", ")}</div>}
                  {p.gaps.length > 0 && <div className="text-xs text-amber-700 dark:text-amber-400">Gaps: {p.gaps.join("; ")}</div>}
                  <div className="mt-1 flex gap-3 text-xs">
                    <a className="text-brand-600" href={p.apply_url} target="_blank" rel="noopener noreferrer">Apply ↗</a>
                    {!a.read_at && <button className="text-slate-500 hover:underline" onClick={() => read.mutate(a.id)}>Mark read</button>}
                    <span className="text-slate-400">{formatDateTime(a.created_at, candidate?.timezone)}</span>
                  </div>
                </div>
                <FitScore score={p.fit_score} />
              </div>
            );
          })}
        </div>
      )}

      <Card title="External deliveries">
        <div className="mb-3 flex flex-wrap items-center gap-2 text-sm">
          <span className="text-slate-500">Send a test:</span>
          {["email", "telegram", "slack"].map((ch) => (
            <Button key={ch} size="sm" onClick={() => test.mutate(ch)} busy={test.isPending && test.variables === ch}>{ch}</Button>
          ))}
          {test.data && (
            <span className={test.data.ok ? "text-emerald-600" : "text-rose-600"}>{test.data.ok ? "Test sent." : test.data.error}</span>
          )}
        </div>
        {q.data?.deliveries.some((d) => d.status === "failed") && (
          <div className="mb-3 flex items-center gap-2 text-sm">
            <Button size="sm" onClick={() => retry.mutate()} busy={retry.isPending}>Retry failed deliveries</Button>
            {retry.data && <span className="text-slate-500">{retry.data.requeued} queued; they go out on the next check.</span>}
          </div>
        )}
        <InlineError error={test.error ?? read.error ?? readAll.error ?? retry.error} />
        {q.data?.deliveries.length ? (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-slate-500">
                <tr><th className="pb-1">Channel</th><th>Status</th><th>Attempts</th><th>Subject</th><th>Sent / next try</th></tr>
              </thead>
              <tbody>
                {q.data.deliveries.map((d) => (
                  <tr key={d.id} className="border-t border-slate-100 dark:border-slate-800" title={d.last_error ?? undefined}>
                    <td className="py-1">{d.channel}</td>
                    <td><Badge tone={d.status === "sent" ? "green" : d.status === "failed" ? "red" : d.status === "skipped" ? "slate" : "amber"}>{d.status}</Badge></td>
                    <td>{d.attempts}</td>
                    <td className="max-w-xs truncate">{d.subject || "—"}</td>
                    <td className="text-xs">{d.sent_at ? formatDateTime(d.sent_at) : d.next_attempt_at ? `retry ${formatDateTime(d.next_attempt_at)}` : "—"}{d.last_error && <span className="block text-rose-600">{d.last_error}</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="text-sm text-slate-500">No external deliveries. Add email, Telegram or Slack on the Profile &amp; CV page.</p>
        )}
      </Card>
    </div>
  );
}
