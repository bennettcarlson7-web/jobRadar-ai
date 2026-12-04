import { useState } from "react";
import { Link } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";
import type { Application, Autofill } from "../types/api";
import { useCandidate } from "../hooks/useCandidate";
import { formatDate, formatDateTime, humanize } from "../services/format";
import { Badge, Button, Card, ErrorState, Field, InlineError, Input, Loading, PageHeader, Select, Textarea, cx } from "../components/ui";
import { NeedCandidate } from "../components/NeedCandidate";

interface AppList {
  statuses: string[];
  items: Application[];
}

const ACTIVE = ["draft", "ready_to_apply", "submitted", "confirmed", "recruiter_response", "screening_requested", "interview_scheduled", "technical_assessment", "technical_interview", "final_interview", "offer_received"];

export function ApplicationsPage() {
  const { candidateId, isLoading } = useCandidate();
  const [selected, setSelected] = useState<number | null>(null);
  const [adding, setAdding] = useState(false);
  const [showClosed, setShowClosed] = useState(false);
  const q = useQuery({
    queryKey: ["applications", candidateId],
    queryFn: () => api.get<AppList>(`/candidates/${candidateId}/applications`),
    enabled: candidateId != null,
  });
  if (isLoading) return <Loading />;
  if (candidateId == null) return <NeedCandidate />;
  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const columns = q.data.statuses.filter((s) => showClosed || ACTIVE.includes(s));
  const sel = q.data.items.find((a) => a.id === selected) ?? null;

  return (
    <div className="space-y-4">
      <PageHeader
        title="Applications"
        subtitle="Track every application. JobRadar never submits applications or contacts employers for you."
        actions={
          <>
            <label className="flex items-center gap-1.5 text-sm">
              <input type="checkbox" checked={showClosed} onChange={(e) => setShowClosed(e.target.checked)} /> Show closed columns
            </label>
            <Button variant="primary" onClick={() => setAdding(true)}>Add external application</Button>
          </>
        }
      />
      {adding && <AddExternal candidateId={candidateId} onDone={() => setAdding(false)} />}
      {q.data.items.length === 0 && (
        <p className="text-sm text-slate-500">No applications yet. Shortlist jobs from their detail page to start tracking.</p>
      )}
      <div className="flex gap-3 overflow-x-auto pb-2">
        {columns.map((status) => {
          const items = q.data!.items.filter((a) => a.status === status);
          return (
            <div key={status} className="w-60 shrink-0 rounded-xl bg-slate-100 p-2 dark:bg-slate-900">
              <div className="mb-2 flex items-center justify-between px-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
                {humanize(status)} <span className="tabular-nums">{items.length}</span>
              </div>
              <div className="space-y-2">
                {items.map((a) => (
                  <button
                    key={a.id}
                    type="button"
                    onClick={() => setSelected(a.id)}
                    className={cx(
                      "focus-ring w-full rounded-lg border bg-white p-2 text-left text-sm shadow-sm dark:bg-slate-800",
                      selected === a.id ? "border-brand-500" : "border-slate-200 dark:border-slate-700",
                    )}
                  >
                    <div className="font-medium leading-snug">{a.job_title}</div>
                    <div className="text-xs text-slate-500">{a.company_name}</div>
                    {a.follow_up_at && <div className="mt-1 text-xs text-amber-600">Follow up {formatDate(a.follow_up_at)}</div>}
                  </button>
                ))}
              </div>
            </div>
          );
        })}
      </div>
      {sel && <ApplicationPanel key={sel.id} app={sel} statuses={q.data.statuses} onClose={() => setSelected(null)} />}
    </div>
  );
}

function AddExternal({ candidateId, onDone }: { candidateId: number; onDone: () => void }) {
  const qc = useQueryClient();
  const [f, setF] = useState({ company_name: "", job_title: "", application_url: "", status: "draft" });
  const add = useMutation({
    mutationFn: () => api.post(`/candidates/${candidateId}/applications`, { ...f, application_url: f.application_url || null }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["applications"] });
      onDone();
    },
  });
  return (
    <Card title="Add an application found elsewhere" action={<Button size="sm" variant="ghost" onClick={onDone}>Cancel</Button>}>
      <form
        className="grid gap-3 sm:grid-cols-4"
        onSubmit={(e) => {
          e.preventDefault();
          add.mutate();
        }}
      >
        <Field label="Company"><Input required value={f.company_name} onChange={(e) => setF({ ...f, company_name: e.target.value })} /></Field>
        <Field label="Role"><Input required value={f.job_title} onChange={(e) => setF({ ...f, job_title: e.target.value })} /></Field>
        <Field label="Application URL"><Input type="url" value={f.application_url} onChange={(e) => setF({ ...f, application_url: e.target.value })} /></Field>
        <Field label="Status">
          <Select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}>
            {ACTIVE.map((s) => <option key={s} value={s}>{humanize(s)}</option>)}
          </Select>
        </Field>
        <div className="sm:col-span-4">
          <Button type="submit" variant="primary" busy={add.isPending}>Add</Button>
          <InlineError error={add.error} />
        </div>
      </form>
    </Card>
  );
}

function toLocalInput(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function ApplicationPanel({ app, statuses, onClose }: { app: Application; statuses: string[]; onClose: () => void }) {
  const qc = useQueryClient();
  const [notes, setNotes] = useState(app.notes ?? "");
  const [followUp, setFollowUp] = useState(toLocalInput(app.follow_up_at));
  const [recruiter, setRecruiter] = useState({ name: app.recruiter?.name ?? "", email: app.recruiter?.email ?? "" });
  const [referral, setReferral] = useState(app.referral_source ?? "");
  const [interview, setInterview] = useState({ when: "", kind: "interview" });
  const [showAutofill, setShowAutofill] = useState(false);
  const invalidate = () => qc.invalidateQueries({ queryKey: ["applications"] });
  const patch = useMutation({ mutationFn: (body: Record<string, unknown>) => api.patch(`/applications/${app.id}`, body), onSuccess: invalidate });
  const addInterview = useMutation({
    mutationFn: () => api.post(`/applications/${app.id}/interviews`, { scheduled_at: new Date(interview.when).toISOString(), kind: interview.kind }),
    onSuccess: () => {
      setInterview({ when: "", kind: "interview" });
      invalidate();
    },
  });
  const del = useMutation({
    mutationFn: () => api.del(`/applications/${app.id}`),
    onSuccess: () => {
      invalidate();
      onClose();
    },
  });
  const autofill = useQuery({
    queryKey: ["autofill", app.id],
    queryFn: () => api.get<Autofill>(`/applications/${app.id}/autofill`),
    enabled: showAutofill,
  });

  return (
    <Card
      title={`${app.job_title} · ${app.company_name}`}
      action={<Button size="sm" variant="ghost" onClick={onClose}>Close</Button>}
    >
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="space-y-3">
          <Field label="Status">
            <Select value={app.status} onChange={(e) => patch.mutate({ status: e.target.value })}>
              {statuses.map((s) => <option key={s} value={s}>{humanize(s)}</option>)}
            </Select>
          </Field>
          <div className="flex flex-wrap gap-2 text-xs text-slate-500">
            {app.posting_id && <Link className="text-brand-600" to={`/jobs/${app.posting_id}`}>View job</Link>}
            {app.application_url && (
              <a className="text-brand-600" href={app.application_url} target="_blank" rel="noopener noreferrer">Official application ↗</a>
            )}
            {app.applied_at && <span>Applied {formatDateTime(app.applied_at)}</span>}
            {app.job_published_at && <span>Job published {formatDateTime(app.job_published_at)}</span>}
            {app.material_id ? <Badge tone="green">Materials attached</Badge> : <Badge>No tailored materials</Badge>}
          </div>
          <Field label="Notes"><Textarea rows={3} value={notes} onChange={(e) => setNotes(e.target.value)} /></Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Follow up on"><Input type="datetime-local" value={followUp} onChange={(e) => setFollowUp(e.target.value)} /></Field>
            <Field label="Referral source"><Input value={referral} onChange={(e) => setReferral(e.target.value)} /></Field>
            <Field label="Recruiter name"><Input value={recruiter.name} onChange={(e) => setRecruiter({ ...recruiter, name: e.target.value })} /></Field>
            <Field label="Recruiter email"><Input type="email" value={recruiter.email} onChange={(e) => setRecruiter({ ...recruiter, email: e.target.value })} /></Field>
          </div>
          <div className="flex gap-2">
            <Button
              variant="primary"
              busy={patch.isPending}
              onClick={() =>
                patch.mutate({
                  notes,
                  follow_up_at: followUp ? new Date(followUp).toISOString() : null,
                  recruiter,
                  referral_source: referral || null,
                })
              }
            >
              Save details
            </Button>
            <Button variant="ghost" onClick={() => confirm("Delete this application record?") && del.mutate()}>Delete</Button>
          </div>
          <InlineError error={patch.error ?? del.error} />
        </div>

        <div className="space-y-4">
          <div>
            <div className="mb-1 text-sm font-medium">Interviews</div>
            {app.interviews.length === 0 && <p className="text-sm text-slate-500">None scheduled.</p>}
            <ul className="space-y-1 text-sm">
              {app.interviews.map((i) => <li key={i.id}>{humanize(i.kind)} · {formatDateTime(i.scheduled_at)}</li>)}
            </ul>
            <form
              className="mt-2 flex flex-wrap gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                addInterview.mutate();
              }}
            >
              <Input className="w-52" type="datetime-local" required value={interview.when} onChange={(e) => setInterview({ ...interview, when: e.target.value })} aria-label="Interview time" />
              <Input className="w-36" value={interview.kind} onChange={(e) => setInterview({ ...interview, kind: e.target.value })} aria-label="Interview type" />
              <Button type="submit" busy={addInterview.isPending}>Add</Button>
            </form>
            <InlineError error={addInterview.error} />
          </div>
          <div>
            <div className="mb-1 text-sm font-medium">History</div>
            <ol className="space-y-0.5 text-xs text-slate-500">
              {app.events.map((e, i) => (
                <li key={i}>
                  {formatDateTime(e.at)}: {e.from ? `${humanize(e.from)} → ` : ""}{humanize(e.to)} {e.note && `(${e.note})`}
                </li>
              ))}
            </ol>
          </div>
          <div>
            <Button size="sm" onClick={() => setShowAutofill((s) => !s)}>{showAutofill ? "Hide" : "Show"} autofill values</Button>
            {showAutofill && (autofill.isLoading ? <Loading /> : autofill.data && <AutofillPanel data={autofill.data} />)}
          </div>
        </div>
      </div>
    </Card>
  );
}

function AutofillPanel({ data }: { data: Autofill }) {
  const [copied, setCopied] = useState<string | null>(null);
  const rows = Object.entries(data.fields)
    .filter(([, v]) => v != null && !(Array.isArray(v) && v.length === 0))
    .map(([k, v]) => [k, Array.isArray(v) ? v.map((x) => (typeof x === "object" ? `${(x as { country: string }).country}: ${humanize((x as { status: string }).status)}` : String(x))).join(", ") : String(v)] as const);
  return (
    <div className="mt-2 rounded-lg bg-slate-50 p-3 text-sm dark:bg-slate-800/50">
      <p className="mb-2 text-xs text-slate-500">{data.note}</p>
      <ul className="space-y-1">
        {rows.map(([k, v]) => (
          <li key={k} className="flex items-center gap-2">
            <span className="w-36 shrink-0 text-xs text-slate-500">{humanize(k)}</span>
            <span className="min-w-0 flex-1 truncate">{v}</span>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                navigator.clipboard?.writeText(v);
                setCopied(k);
              }}
            >
              {copied === k ? "Copied" : "Copy"}
            </Button>
          </li>
        ))}
      </ul>
    </div>
  );
}
