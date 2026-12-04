import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, qs } from "../services/api";
import { formatDateTime, relativeTime } from "../services/format";
import { useTeam } from "../hooks/useTeam";
import { useLive } from "../hooks/useLive";
import type { ReviewItem, Task } from "../types/tracking";
import { Modal, STATUS_LABELS } from "../components/teamUi";
import { Badge, Button, Card, Details, Empty, ErrorState, Field, InlineError, Input, Loading, PageHeader, Select, cx } from "../components/ui";

const KIND_HELP: Record<string, string> = {
  unmatched: "No tracked application matches this email.",
  ambiguous: "It could belong to more than one application.",
  low_confidence: "The email's meaning is uncertain.",
  external_confirmation: "An employer confirmed an application JobRadar does not track yet.",
  conflict: "It would conflict with what the timeline already shows.",
};
const EVENT_TYPES = ["APPLICATION_CONFIRMATION", "RECRUITER_RESPONSE", "SCREENING_REQUEST", "INTERVIEW_INVITATION",
  "INTERVIEW_CONFIRMATION", "ASSESSMENT_REQUEST", "INTERVIEW_RESCHEDULE", "INTERVIEW_CANCELLATION", "FINAL_INTERVIEW",
  "OFFER", "REJECTION", "FOLLOW_UP"];

/** Tasks created from email events and time (interviews, deadlines, stale applications, sync failures), plus
 * recruitment emails that need a person's decision. Drafts are suggestions; JobRadar never sends email. */
export function ActionCenterPage() {
  const team = useTeam();
  const qc = useQueryClient();
  const [params] = useSearchParams();
  const [scope, setScope] = useState<"mine" | "all">(team.role === "manager" || team.role === "reviewer" ? "all" : "mine");
  const [status, setStatus] = useState<"open" | "done">("open");
  const tasks = useQuery({ queryKey: ["tracking-tasks", scope, status], queryFn: () => api.get<Task[]>(`/tracking/tasks${qs({ scope, status })}`) });
  const reviews = useQuery({ queryKey: ["tracking-reviews"], queryFn: () => api.get<ReviewItem[]>("/tracking/reviews") });
  useLive({ invalidate: [["tracking-tasks"], ["tracking-reviews"]], intervalMs: 30000 });
  const [draft, setDraft] = useState<Task | null>(null);
  const [error, setError] = useState<unknown>(null);
  const focusReview = Number(params.get("review")) || null;
  const update = async (t: Task, body: Record<string, unknown>) => {
    setError(null);
    try {
      await api.patch(`/tracking/tasks/${t.id}`, body);
      qc.invalidateQueries({ queryKey: ["tracking-tasks"] });
    } catch (e) {
      setError(e);
    }
  };
  const now = Date.now();
  return (
    <div>
      <PageHeader title="Action center" subtitle="What needs doing next, across the candidates you work with." />
      <h2 className="mb-2 text-sm font-semibold">Emails waiting for a decision ({reviews.data?.length ?? 0})</h2>
      {reviews.isLoading ? <Loading /> : reviews.error ? <ErrorState error={reviews.error} /> : !reviews.data?.length ? (
        <p className="mb-6 text-sm text-slate-500">Nothing to decide. Uncertain email events appear here instead of changing applications.</p>
      ) : (
        <div className="mb-6 space-y-3" data-testid="review-queue">
          {reviews.data.map((r) => <ReviewCard key={r.id} r={r} focused={r.id === focusReview} isManager={team.isManager} />)}
        </div>
      )}

      <div className="mb-2 flex flex-wrap items-center gap-2">
        <h2 className="text-sm font-semibold">Tasks</h2>
        <div className="w-52"><Select aria-label="Whose tasks" value={scope} onChange={(e) => setScope(e.target.value as "mine" | "all")}>
          <option value="mine">Mine</option><option value="all">Everyone I can see</option>
        </Select></div>
        <div className="w-36"><Select aria-label="Task status" value={status} onChange={(e) => setStatus(e.target.value as "open" | "done")}>
          <option value="open">Open</option><option value="done">Done</option>
        </Select></div>
      </div>
      <InlineError error={error} />
      {tasks.isLoading ? <Loading /> : tasks.error ? <ErrorState error={tasks.error} /> : !tasks.data?.length ? (
        <Empty title={status === "open" ? "No open tasks" : "Nothing completed yet"} />
      ) : (
        <ul className="space-y-2" data-testid="task-list">
          {tasks.data.map((t) => {
            const overdue = t.status === "open" && t.due_at && new Date(t.due_at).getTime() < now;
            return (
              <li key={t.id} className="rounded-xl border border-slate-200 bg-white p-3 text-sm dark:border-slate-800 dark:bg-slate-900" data-testid="task">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Badge tone={t.priority === "high" ? "red" : t.priority === "low" ? "slate" : "blue"}>{t.priority}</Badge>
                      <Badge>{t.kind_label}</Badge>
                      <span className="font-medium">{t.title}</span>
                    </div>
                    <div className="mt-0.5 text-xs text-slate-500">
                      {t.candidate ?? "—"} · owner {t.owner ?? "unassigned"} ·{" "}
                      <span className={cx(overdue && "font-semibold text-red-600")}>due {t.due_at ? `${formatDateTime(t.due_at)} (${relativeTime(t.due_at)})` : "—"}</span>
                      {t.application_id && t.candidate_id && <> · <Link className="text-brand-600 hover:underline" to={`/candidates/${t.candidate_id}/tracking?application=${t.application_id}`}>Open application</Link></>}
                    </div>
                    {t.details && <p className="mt-1 whitespace-pre-line text-xs text-slate-600 dark:text-slate-400">{t.details}</p>}
                  </div>
                  {t.status === "open" && (
                    <div className="flex shrink-0 gap-1">
                      {t.draft && <Button size="sm" onClick={() => setDraft(t)}>Suggested reply</Button>}
                      {!t.owner_id && <Button size="sm" onClick={() => update(t, { owner_id: team.me?.user.id })}>Take it</Button>}
                      <Button size="sm" variant="primary" onClick={() => update(t, { status: "done" })}>Done</Button>
                      <Button size="sm" variant="ghost" onClick={() => update(t, { status: "dismissed" })}>Dismiss</Button>
                    </div>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
      {draft?.draft && (
        <Modal title="Suggested reply (draft)" onClose={() => setDraft(null)}>
          <p className="mb-2 text-xs text-amber-700">{draft.draft.note}</p>
          <Field label="Subject"><Input readOnly value={draft.draft.subject} /></Field>
          <pre className="mt-2 max-h-72 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-50 p-2 text-sm dark:bg-slate-900" data-testid="draft-body">{draft.draft.body}</pre>
          <p className="mt-1 text-xs text-slate-500">Based on: {draft.draft.grounded_on.join(", ")}.</p>
          <div className="mt-3 flex justify-end gap-2">
            <Button onClick={() => void navigator.clipboard?.writeText(`${draft.draft?.subject}\n\n${draft.draft?.body}`)}>Copy</Button>
            <Button variant="primary" onClick={() => setDraft(null)}>Close</Button>
          </div>
        </Modal>
      )}
    </div>
  );
}

function ReviewCard({ r, focused, isManager }: { r: ReviewItem; focused: boolean; isManager: boolean }) {
  const qc = useQueryClient();
  const [appId, setAppId] = useState(String(r.application_id ?? r.options[0]?.application_id ?? ""));
  const [eventType, setEventType] = useState(r.proposal.event_type ?? r.email?.event_type ?? "");
  const [title, setTitle] = useState(r.proposal.job_title ?? "");
  const [company, setCompany] = useState(r.proposal.employer ?? "");
  const [subAt, setSubAt] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const act = async (action: string, extra: Record<string, unknown> = {}) => {
    setError(null);
    setBusy(true);
    try {
      await api.post(`/tracking/reviews/${r.id}/resolve`, { action, event_type: eventType || null, ...extra });
      qc.invalidateQueries({ queryKey: ["tracking-reviews"] });
      qc.invalidateQueries({ queryKey: ["tracking-tasks"] });
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const m = r.email;
  return (
    <div data-testid="review-item">
    <Card className={cx(focused && "ring-2 ring-brand-500")}>
      <div className="flex flex-wrap items-center gap-1.5 text-sm" data-testid="review-card">
        <Badge tone={r.kind === "conflict" ? "red" : "amber"}>{r.kind.replace(/_/g, " ")}</Badge>
        <span className="font-medium">{r.candidate}</span>
        {m && <span className="text-slate-500">· {m.from_name || m.from} · {m.received_at ? formatDateTime(m.received_at) : ""}</span>}
      </div>
      <p className="mt-1 text-sm">{r.reason}</p>
      <p className="text-xs text-slate-500">{KIND_HELP[r.kind]}</p>
      {m && (
        <Details summary={`“${m.subject ?? "(no subject)"}” · read as ${m.event_type?.replace(/_/g, " ").toLowerCase() ?? "unknown"}${m.confidence != null ? ` (${Math.round(m.confidence * 100)}%)` : ""}`}>
          <pre className="max-h-48 overflow-auto whitespace-pre-wrap text-xs text-slate-600 dark:text-slate-400">{m.excerpt}</pre>
        </Details>
      )}
      <div className="mt-2 grid gap-2 sm:grid-cols-3">
        <Field label="What is it?">
          <Select value={eventType} onChange={(e) => setEventType(e.target.value)}>
            {EVENT_TYPES.map((t) => <option key={t} value={t}>{t.replace(/_/g, " ").toLowerCase()}</option>)}
          </Select>
        </Field>
        {r.kind !== "external_confirmation" && (
          <Field label="Which application?" className="sm:col-span-2">
            <Select value={appId} onChange={(e) => setAppId(e.target.value)}>
              <option value="">Choose…</option>
              {r.options.map((o) => <option key={o.application_id} value={o.application_id}>{o.label} · {STATUS_LABELS[o.status] ?? o.status}{o.score != null ? ` · match ${Math.round(o.score * 100)}%` : ""}</option>)}
            </Select>
          </Field>
        )}
        {r.kind === "external_confirmation" && (
          <>
            <Field label="Employer"><Input value={company} onChange={(e) => setCompany(e.target.value)} /></Field>
            <Field label="Job title"><Input value={title} onChange={(e) => setTitle(e.target.value)} /></Field>
          </>
        )}
      </div>
      {r.proposal.needs_submission && (
        <Field label="When was it submitted?" hint="Required: the application was never recorded as submitted">
          <Input type="datetime-local" value={subAt} onChange={(e) => setSubAt(e.target.value)} />
        </Field>
      )}
      {r.kind === "external_confirmation" && (
        <label className="mt-2 flex items-start gap-2 text-sm">
          <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} className="mt-0.5" />
          <span>I confirm this candidate really submitted this application.</span>
        </label>
      )}
      <InlineError error={error} />
      <div className="mt-2 flex flex-wrap gap-2">
        {r.kind === "external_confirmation" ? (
          <Button variant="primary" size="sm" busy={busy} disabled={!confirmed || !title || !company}
            onClick={() => act("create_external", { confirmed: true, job_title: title, company_name: company })}>Record application</Button>
        ) : r.proposal.needs_submission ? (
          <Button variant="primary" size="sm" busy={busy} disabled={!appId || !subAt}
            onClick={() => act("confirm_submission", { application_id: Number(appId), submission: { method: "employer_site", submitted_at: new Date(subAt).toISOString() } })}>
            Confirm submission and apply</Button>
        ) : (
          <Button variant="primary" size="sm" busy={busy} disabled={!appId} onClick={() => act("link", { application_id: Number(appId) })}>Apply to this application</Button>
        )}
        <Button size="sm" onClick={() => act("unrelated")}>Not about an application</Button>
        <Button size="sm" variant="ghost" onClick={() => act("dismiss")}>Dismiss</Button>
        {isManager && m?.provider === "manual" && <span className="text-xs text-slate-500">Wrong candidate? Re-add the email under the right candidate.</span>}
      </div>
    </Card>
    </div>
  );
}
