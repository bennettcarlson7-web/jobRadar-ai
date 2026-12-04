import { useState, type ReactNode } from "react";
import { api } from "../services/api";
import type { TeamApplication, TeamMetric } from "../types/team";
import { Badge, Button, Field, InlineError, Input, Select, Textarea, cx } from "./ui";

export const ASSIGNMENT_LABELS: Record<string, string> = {
  unassigned: "Unassigned",
  assigned: "Assigned",
  claimed: "Claimed",
  in_progress: "In progress",
  awaiting_review: "Awaiting review",
  ready_to_apply: "Ready to apply",
  completed: "Completed",
  released: "Released",
  expired: "Expired",
};

/** Overall status (14-state tracking model) plus the draft preparation stages shown while a draft. */
export const STATUS_LABELS: Record<string, string> = {
  draft: "Draft",
  ready_to_apply: "Ready to apply",
  submitted: "Submitted",
  confirmed: "Confirmed",
  recruiter_response: "Recruiter response",
  screening_requested: "Screening requested",
  interview_scheduled: "Interview scheduled",
  technical_assessment: "Technical assessment",
  technical_interview: "Technical interview",
  final_interview: "Final interview",
  offer_received: "Offer received",
  rejected: "Rejected",
  withdrawn: "Withdrawn",
  closed: "Closed",
};

export const APPLICATION_LABELS: Record<string, string> = {
  shortlisted: "Shortlisted",
  preparing: "Preparing",
  awaiting_review: "Awaiting review",
  ...STATUS_LABELS,
};

/** Where an application sits: the draft stage while a draft, otherwise its status. */
export function phaseOf(a: { status: string; draft_stage?: string | null; phase?: string }): string {
  return a.phase ?? (a.status === "draft" ? a.draft_stage ?? "shortlisted" : a.status);
}

/** Kanban columns group related phases. */
export const KANBAN: { title: string; statuses: string[] }[] = [
  { title: "Draft", statuses: ["draft", "shortlisted", "preparing"] },
  { title: "In review", statuses: ["awaiting_review"] },
  { title: "Ready", statuses: ["ready_to_apply"] },
  { title: "Submitted", statuses: ["submitted", "confirmed"] },
  { title: "Responses", statuses: ["recruiter_response", "screening_requested"] },
  { title: "Interviews", statuses: ["interview_scheduled", "technical_assessment", "technical_interview", "final_interview"] },
  { title: "Outcome", statuses: ["offer_received", "rejected", "withdrawn", "closed"] },
];

const GREEN = ["submitted", "confirmed", "completed", "offer_received", "recruiter_response", "screening_requested",
  "interview_scheduled", "technical_assessment", "technical_interview", "final_interview"];

export function StatusBadge({ status, kind = "application" }: { status: string; kind?: "application" | "assignment" }) {
  const labels = kind === "assignment" ? ASSIGNMENT_LABELS : APPLICATION_LABELS;
  const tone =
    status === "awaiting_review" ? "amber"
    : GREEN.includes(status) ? "green"
    : ["ready_to_apply"].includes(status) ? "teal"
    : ["in_progress", "preparing", "claimed", "assigned", "draft", "shortlisted"].includes(status) ? "blue"
    : ["rejected", "expired", "withdrawn"].includes(status) ? "red"
    : "slate";
  return <Badge tone={tone}>{labels[status] ?? status}</Badge>;
}

export function DraftBadge({ draft }: { draft: boolean }) {
  return draft ? (
    <Badge tone="amber" title="Generated draft. Not approved for use with employers.">AI/rule draft · not approved</Badge>
  ) : (
    <Badge tone="green" title="Approved for use">Approved final</Badge>
  );
}

export function formatMetric(m: TeamMetric | undefined): string {
  if (!m || m.value == null) return "—";
  if (m.unit === "ratio") return `${Math.round(m.value * 100)}%`;
  if (m.unit === "hours") return `${m.value}h`;
  return String(m.value);
}

export function Kpi({ label, metric, testId }: { label: string; metric: TeamMetric | undefined; testId?: string }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-slate-900" title={metric?.definition}>
      <div className="text-xs text-slate-500">{label}</div>
      <div className="mt-1 text-2xl font-semibold text-slate-900 dark:text-white" data-testid={testId ?? `kpi-${label}`}>
        {formatMetric(metric)}
      </div>
      {metric?.n != null && <div className="text-[11px] text-slate-400">n = {metric.n}</div>}
    </div>
  );
}

export function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" role="dialog" aria-modal="true" aria-label={title}
      onKeyDown={(e) => e.key === "Escape" && onClose()}>
      <div className="w-full max-w-lg rounded-xl bg-white p-4 shadow-xl dark:bg-slate-900">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-base font-semibold">{title}</h2>
          <button className="focus-ring rounded px-2 text-slate-500" aria-label="Close" onClick={onClose}>✕</button>
        </div>
        {children}
      </div>
    </div>
  );
}

/** Recording a submission needs an explicit confirmation; opening the employer page is never a submission. */
export function SubmitDialog({ app, onDone, onClose }: { app: TeamApplication; onDone: (a: TeamApplication) => void; onClose: () => void }) {
  const [method, setMethod] = useState("employer_site");
  const [reference, setReference] = useState("");
  const [when, setWhen] = useState("");
  const [note, setNote] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  return (
    <Modal title="Record the submission" onClose={onClose}>
      <p className="mb-3 text-sm text-slate-600 dark:text-slate-400">
        {app.job_title} at {app.company_name}. Only record this after the application was actually submitted on the
        employer's site by the candidate or their authorized representative.
      </p>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="How was it submitted?">
          <Select value={method} onChange={(e) => setMethod(e.target.value)}>
            <option value="employer_site">Employer's application site</option>
            <option value="email">Email to the employer</option>
            <option value="referral">Referral</option>
            <option value="recruiter">Through a recruiter</option>
            <option value="other">Other</option>
          </Select>
        </Field>
        <Field label="Submitted at" hint="Leave empty for now">
          <Input type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} />
        </Field>
        <Field label="Confirmation reference" hint="Confirmation number or email subject" className="sm:col-span-2">
          <Input value={reference} onChange={(e) => setReference(e.target.value)} maxLength={200} />
        </Field>
        <Field label="Note" className="sm:col-span-2">
          <Textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} />
        </Field>
      </div>
      <label className="mt-3 flex items-start gap-2 text-sm">
        <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} className="mt-0.5" />
        <span>I confirm this application was submitted. Opening the employer's page does not count.</span>
      </label>
      <InlineError error={error} />
      <div className="mt-4 flex justify-end gap-2">
        <Button onClick={onClose}>Cancel</Button>
        <Button
          variant="primary"
          disabled={!confirmed}
          busy={busy}
          onClick={async () => {
            setBusy(true);
            setError(null);
            try {
              const a = await api.post<TeamApplication>(`/work/applications/${app.id}/submit`, {
                confirmed: true, method, reference: reference || null, note: note || null,
                submitted_at: when ? new Date(when).toISOString() : null,
              });
              onDone(a);
            } catch (e) {
              setError(e);
            } finally {
              setBusy(false);
            }
          }}
        >
          Record submission
        </Button>
      </div>
    </Modal>
  );
}

export function Table({ head, children, className }: { head: ReactNode[]; children: ReactNode; className?: string }) {
  return (
    <div className={cx("overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-800", className)}>
      <table className="min-w-full divide-y divide-slate-200 text-sm dark:divide-slate-800">
        <thead className="bg-slate-50 text-left text-xs font-medium uppercase tracking-wide text-slate-500 dark:bg-slate-900">
          <tr>{head.map((h, i) => <th key={i} className="whitespace-nowrap px-3 py-2">{h}</th>)}</tr>
        </thead>
        <tbody className="divide-y divide-slate-100 bg-white dark:divide-slate-800 dark:bg-slate-950">{children}</tbody>
      </table>
    </div>
  );
}

export function pct(v: number | null | undefined): string {
  return v == null ? "—" : `${Math.round(v * 100)}%`;
}

export function num(v: number | null | undefined, digits = 0): string {
  return v == null ? "—" : v.toFixed(digits);
}
