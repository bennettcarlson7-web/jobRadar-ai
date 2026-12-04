import { useState } from "react";
import { Link } from "react-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";
import { formatDateTime } from "../services/format";
import type { TeamApplication } from "../types/team";
import { eventLabel, type Timeline, type TimelineEvent } from "../types/tracking";
import { STATUS_LABELS, StatusBadge, SubmitDialog, phaseOf } from "../components/teamUi";
import { Badge, Button, Card, Details, ErrorState, ExternalLink, Field, InlineError, Input, Loading, Select, Textarea } from "../components/ui";

const SOURCE_LABEL: Record<string, string> = {
  manual: "Manual", email: "Email", email_review: "Email (reviewed)", correction: "Correction", system: "System",
  import: "Import",
};

/** The complete chronological record of one application, with the actions the viewer may take. */
export function ApplicationTimeline({ id, onChanged }: { id: number; onChanged?: () => void }) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["timeline", id], queryFn: () => api.get<Timeline>(`/tracking/applications/${id}`),
    refetchInterval: 15000 });
  const [error, setError] = useState<unknown>(null);
  const [submitting, setSubmitting] = useState(false);
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["timeline", id] });
    qc.invalidateQueries({ queryKey: ["tracking-rows"] });
    qc.invalidateQueries({ queryKey: ["team-applications"] });
    onChanged?.();
  };
  const run = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
      refresh();
    } catch (e) {
      setError(e);
    }
  };
  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <ErrorState error={q.error} />;
  const t = q.data;
  const a = t.application;
  const moves = t.allowed_next.filter((s) => s !== "submitted" && s !== "draft");
  return (
    <div className="space-y-3" data-testid="application-timeline">
      <div className="flex flex-wrap items-center gap-1.5">
        <StatusBadge status={phaseOf(a)} />
        {a.bidder && <Badge tone="blue">Bidder: {a.bidder}</Badge>}
        {a.requisition_id && <Badge>Ref {a.requisition_id}</Badge>}
        {a.confirmation_evidence.length > 0 && <Badge tone="green">Confirmation on file</Badge>}
        {a.application_url && <ExternalLink href={a.application_url} className="text-xs">Official application page</ExternalLink>}
        {a.posting_id && <Link className="text-xs text-brand-600 hover:underline" to={`/jobs/${a.posting_id}`}>Job</Link>}
      </div>
      {a.next_action && (
        <p className="rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-950 dark:text-amber-200">
          Next: {a.next_action}{a.next_action_due_at ? ` · due ${formatDateTime(a.next_action_due_at)}` : ""}
        </p>
      )}
      <dl className="grid grid-cols-2 gap-x-3 gap-y-1 text-xs">
        <dt className="text-slate-500">Submitted</dt><dd>{a.applied_at ? formatDateTime(a.applied_at) : "—"}{a.submission ? ` · ${a.submission.method.replace("_", " ")}` : ""}</dd>
        <dt className="text-slate-500">Confirmed</dt><dd>{a.confirmed_at ? formatDateTime(a.confirmed_at) : "—"}</dd>
        <dt className="text-slate-500">Source</dt><dd>{a.source ?? "—"}</dd>
        <dt className="text-slate-500">Resume version</dt><dd>{a.resume_version_id ? `#${a.resume_version_id}` : "—"}</dd>
        <dt className="text-slate-500">Latest activity</dt><dd>{a.last_activity_at ? formatDateTime(a.last_activity_at) : "—"}</dd>
        <dt className="text-slate-500">Outcome</dt><dd>{a.outcome ? STATUS_LABELS[a.outcome] ?? a.outcome : "—"}</dd>
      </dl>

      {t.can_work && (
        <div className="flex flex-wrap gap-2" aria-label="Status actions">
          {t.allowed_next.includes("submitted") && !a.submission && (
            <Button variant="primary" size="sm" onClick={() => setSubmitting(true)}>Record submission…</Button>
          )}
          {moves.map((s) => (
            <Button key={s} size="sm" onClick={() => run(() => api.post(`/tracking/applications/${id}/events`, { kind: "status", status: s }))}>
              {STATUS_LABELS[s]}
            </Button>
          ))}
        </div>
      )}
      <InlineError error={error} />

      {(t.interviews.length > 0 || t.assessments.length > 0) && (
        <Card title="Interviews and assessments">
          <ul className="space-y-2 text-sm">
            {t.interviews.map((i) => (
              <li key={i.id} className="flex flex-wrap items-center justify-between gap-2">
                <span>
                  <span className="font-medium capitalize">{i.stage}</span> round {i.round} ·{" "}
                  {i.scheduled_at ? formatDateTime(i.scheduled_at) : "time not agreed"}{i.timezone ? ` (${i.timezone})` : ""}{" "}
                  <Badge tone={i.status === "cancelled" ? "red" : i.status === "completed" ? "green" : "blue"}>{i.status}</Badge>
                  {i.meeting_link && <> · <ExternalLink href={i.meeting_link} className="text-xs">Meeting link</ExternalLink></>}
                  {i.history.length > 1 && <span className="text-xs text-slate-500"> · {i.history.length - 1} change(s)</span>}
                </span>
                {t.can_work && !["completed", "cancelled"].includes(i.status) && (
                  <span className="flex gap-1">
                    <Button size="sm" onClick={() => run(() => api.patch(`/tracking/interviews/${i.id}`, { status: "completed" }))}>Done</Button>
                    <Button size="sm" variant="ghost" onClick={() => run(() => api.patch(`/tracking/interviews/${i.id}`, { status: "cancelled" }))}>Cancel</Button>
                  </span>
                )}
              </li>
            ))}
            {t.assessments.map((x) => (
              <li key={`a${x.id}`} className="flex flex-wrap items-center justify-between gap-2">
                <span>Assessment{x.platform ? ` (${x.platform})` : ""} · due {x.deadline_at ? formatDateTime(x.deadline_at) : "not stated"}{" "}
                  <Badge tone={x.status === "pending" ? "amber" : "green"}>{x.status}</Badge></span>
                {t.can_work && x.status === "pending" && (
                  <Button size="sm" onClick={() => run(() => api.patch(`/tracking/assessments/${x.id}`, { status: "submitted" }))}>Mark submitted</Button>
                )}
              </li>
            ))}
          </ul>
        </Card>
      )}

      {t.can_work && <AddEvent id={id} hasSubmission={!!a.submission} onDone={refresh} />}
      {t.can_correct && <Correction id={id} current={a.status} onDone={refresh} />}

      <div>
        <h3 className="mb-1 text-sm font-semibold">Timeline</h3>
        <ol className="relative space-y-2 border-l border-slate-200 pl-4 dark:border-slate-800" data-testid="timeline">
          {t.timeline.map((e) => <TimelineRow key={e.id} e={e} />)}
        </ol>
      </div>
      <Details summary={`Status history (${t.status_history.length})`}>
        <ul className="space-y-1 text-xs">
          {t.status_history.map((h, i) => (
            <li key={i}>
              {formatDateTime(h.effective_at ?? h.changed_at)} · {h.from ? `${STATUS_LABELS[h.from] ?? h.from} → ` : ""}{STATUS_LABELS[h.to] ?? h.to}
              {" · "}{h.actor ?? SOURCE_LABEL[h.source] ?? h.source}{h.is_correction ? " · correction" : ""}{h.reason ? ` · ${h.reason}` : ""}
            </li>
          ))}
        </ul>
      </Details>
      {submitting && (
        <SubmitDialog app={{ id, job_title: a.job_title, company_name: a.company_name } as TeamApplication}
          onClose={() => setSubmitting(false)} onDone={() => { setSubmitting(false); refresh(); }} />
      )}
    </div>
  );
}

function TimelineRow({ e }: { e: TimelineEvent }) {
  const changed = e.effect === "applied" && e.from !== e.to;
  return (
    <li className="text-xs" data-testid="timeline-event">
      <span className="absolute -left-1.5 mt-1 h-3 w-3 rounded-full border-2 border-white bg-brand-500 dark:border-slate-950" />
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="font-medium text-slate-900 dark:text-white">{formatDateTime(e.occurred_at)}</span>
        <span>{eventLabel(e.event_type)}</span>
        {changed && <span className="text-slate-500">{e.from ? `${STATUS_LABELS[e.from] ?? e.from} → ` : ""}{STATUS_LABELS[e.to] ?? e.to}</span>}
        {e.effect === "superseded" && <Badge tone="amber" title="Older than the current status, so it did not change it">Superseded</Badge>}
        <Badge tone={e.source.startsWith("email") ? "teal" : e.source === "correction" ? "amber" : "slate"}>{SOURCE_LABEL[e.source] ?? e.source}</Badge>
        {e.confidence != null && <span className="text-slate-500">{Math.round(e.confidence * 100)}% confidence</span>}
      </div>
      <div className="text-slate-500">
        {e.candidate} · {e.actor ?? "—"}{e.note && e.note !== eventLabel(e.event_type) ? ` · ${e.note}` : ""}
      </div>
      {e.email && (
        <div className="mt-0.5 text-slate-500">
          ✉ {e.email.purged ? "content removed (retention)" : `“${e.email.subject ?? ""}”`} from {e.email.from}
        </div>
      )}
      {e.evidence.filter((x) => x.kind === "quote").slice(0, 2).map((x, i) => (
        <blockquote key={i} className="mt-0.5 border-l-2 border-slate-300 pl-2 italic text-slate-500 dark:border-slate-700">{x.quote}</blockquote>
      ))}
    </li>
  );
}

function AddEvent({ id, hasSubmission, onDone }: { id: number; hasSubmission: boolean; onDone: () => void }) {
  const [kind, setKind] = useState("note");
  const [when, setWhen] = useState("");
  const [note, setNote] = useState("");
  const [stage, setStage] = useState("technical");
  const [error, setError] = useState<unknown>(null);
  return (
    <Details summary="Add an event or interview">
      <div className="grid gap-2 sm:grid-cols-2">
        <Field label="What happened">
          <Select value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="note">Note</option>
            <option value="recruiter_contact">Recruiter contact</option>
            <option value="follow_up_sent">Follow-up sent</option>
            {hasSubmission && <option value="interview">Interview scheduled</option>}
          </Select>
        </Field>
        <Field label={kind === "interview" ? "Interview time" : "When"} hint="Leave empty for now">
          <Input type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} />
        </Field>
        {kind === "interview" && (
          <Field label="Stage">
            <Select value={stage} onChange={(e) => setStage(e.target.value)}>
              <option value="screening">Screening</option><option value="technical">Technical</option>
              <option value="final">Final</option><option value="other">Other</option>
            </Select>
          </Field>
        )}
        <Field label="Notes" className="sm:col-span-2"><Textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} /></Field>
      </div>
      <InlineError error={error} />
      <Button size="sm" className="mt-2" onClick={async () => {
        setError(null);
        try {
          const at = when ? new Date(when).toISOString() : null;
          if (kind === "interview") {
            await api.post(`/tracking/applications/${id}/interviews`, { stage, status: at ? "scheduled" : "requested", scheduled_at: at, notes: note || null });
          } else {
            await api.post(`/tracking/applications/${id}/events`, { kind, occurred_at: at, note: note || null });
          }
          setNote("");
          setWhen("");
          onDone();
        } catch (e) {
          setError(e);
        }
      }}>Add</Button>
    </Details>
  );
}

function Correction({ id, current, onDone }: { id: number; current: string; onDone: () => void }) {
  const [status, setStatus] = useState(current);
  const [reason, setReason] = useState("");
  const [error, setError] = useState<unknown>(null);
  return (
    <Details summary="Correct the status (manager)">
      <p className="mb-2 text-xs text-slate-500">Use this to fix a mistake in any direction. The reason is kept in the timeline and the audit log.</p>
      <div className="grid gap-2 sm:grid-cols-2">
        <Select aria-label="Corrected status" value={status} onChange={(e) => setStatus(e.target.value)}>
          {Object.entries(STATUS_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </Select>
        <Input aria-label="Reason" placeholder="Reason (required)" value={reason} onChange={(e) => setReason(e.target.value)} maxLength={500} />
      </div>
      <InlineError error={error} />
      <Button size="sm" className="mt-2" disabled={status === current || reason.trim().length < 5} onClick={async () => {
        setError(null);
        try {
          await api.post(`/tracking/applications/${id}/correct`, { status, reason });
          setReason("");
          onDone();
        } catch (e) {
          setError(e);
        }
      }}>Save correction</Button>
    </Details>
  );
}
