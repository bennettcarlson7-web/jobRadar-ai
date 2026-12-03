import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, qs } from "../services/api";
import { formatDateTime, relativeTime } from "../services/format";
import type { TeamApplication } from "../types/team";
import { useTeam } from "../hooks/useTeam";
import { useCandidate } from "../hooks/useCandidate";
import { APPLICATION_LABELS, KANBAN, Modal, StatusBadge, SubmitDialog, Table } from "../components/teamUi";
import { Badge, Button, Card, Empty, ErrorState, Field, InlineError, Input, Loading, PageHeader, Select, Textarea, cx } from "../components/ui";

/** Applications for the whole team (managers, reviewers) or your own (bidders, candidates): Kanban or table. */
export function TeamApplicationsPage({ mine = false }: { mine?: boolean }) {
  const team = useTeam();
  const qc = useQueryClient();
  const { candidates } = useCandidate();
  const [params, setParams] = useSearchParams();
  const view = params.get("view") === "table" ? "table" : "board";
  const [search, setSearch] = useState("");
  const [candidate, setCandidate] = useState("");
  const [bidder, setBidder] = useState("");
  const [status, setStatus] = useState("");
  const [showExternal, setShowExternal] = useState(false);
  const openId = Number(params.get("application")) || null;
  const q = useQuery({
    queryKey: ["team-applications", mine, search, candidate, bidder, status],
    queryFn: () => api.get<{ items: TeamApplication[] }>(`/work/applications${qs({ mine, q: search, candidate_id: candidate, bidder_id: bidder, status })}`),
  });
  const items = q.data?.items ?? [];
  const setOpen = (id: number | null) => {
    const next = new URLSearchParams(params);
    if (id) next.set("application", String(id));
    else next.delete("application");
    setParams(next, { replace: true });
  };
  const canWork = team.role === "manager" || team.role === "bidder";

  return (
    <div>
      <PageHeader
        title={mine ? "My applications" : "Applications"}
        subtitle="Every status change is recorded with who made it. Applied requires a confirmed submission."
        actions={
          <>
            <div className="inline-flex rounded-lg border border-slate-300 p-0.5 text-sm dark:border-slate-700" role="group" aria-label="View">
              {(["board", "table"] as const).map((v) => (
                <button key={v} className={cx("focus-ring rounded-md px-2.5 py-1", view === v && "bg-brand-600 text-white")}
                  onClick={() => { const n = new URLSearchParams(params); n.set("view", v); setParams(n, { replace: true }); }}>
                  {v === "board" ? "Kanban" : "Table"}
                </button>
              ))}
            </div>
            {canWork && <Button onClick={() => setShowExternal(true)}>Record outside application</Button>}
          </>
        }
      />
      <div className="mb-3 grid gap-2 sm:grid-cols-4">
        <Input aria-label="Search" placeholder="Search title or company" value={search} onChange={(e) => setSearch(e.target.value)} />
        <Select aria-label="Candidate" value={candidate} onChange={(e) => setCandidate(e.target.value)}>
          <option value="">All candidates</option>
          {candidates.map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}
        </Select>
        {!mine && team.members.length > 0 && (
          <Select aria-label="Bidder" value={bidder} onChange={(e) => setBidder(e.target.value)}>
            <option value="">All bidders</option>
            {team.members.filter((m) => m.role === "bidder").map((m) => <option key={m.user_id} value={m.user_id}>{m.display_name}</option>)}
          </Select>
        )}
        {view === "table" && (
          <Select aria-label="Status filter" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">All statuses</option>
            {Object.entries(APPLICATION_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </Select>
        )}
      </div>
      {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} /> : items.length === 0 ? (
        <Empty title="No applications yet">They appear here when work starts on an opportunity.</Empty>
      ) : view === "board" ? (
        <div className="flex gap-3 overflow-x-auto pb-2" data-testid="kanban">
          {KANBAN.map((col) => {
            const cards = items.filter((a) => col.statuses.includes(a.status));
            return (
              <div key={col.title} className="w-60 shrink-0 rounded-xl bg-slate-100 p-2 dark:bg-slate-900">
                <h2 className="mb-2 px-1 text-xs font-semibold uppercase tracking-wide text-slate-500">{col.title} ({cards.length})</h2>
                <div className="space-y-2">
                  {cards.map((a) => (
                    <button key={a.id} onClick={() => setOpen(a.id)} className="focus-ring w-full rounded-lg bg-white p-2 text-left text-sm shadow-sm dark:bg-slate-950">
                      <div className="font-medium text-slate-900 dark:text-white">{a.job_title}</div>
                      <div className="text-xs text-slate-500">{a.company_name}</div>
                      <div className="mt-1 flex flex-wrap gap-1 text-xs">
                        <Badge>{a.candidate_label ?? `#${a.candidate_id}`}</Badge>
                        {a.bidder && <Badge tone="blue">{a.bidder}</Badge>}
                        {a.quality_score != null && <Badge tone={a.quality_score < 60 ? "red" : "green"}>Q {Math.round(a.quality_score)}</Badge>}
                      </div>
                    </button>
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        <Table head={["Job", "Candidate", "Bidder", "Status", "Fit", "Quality", "Submitted", "Updated"]}>
          {items.map((a) => (
            <tr key={a.id} className="cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-900" onClick={() => setOpen(a.id)}>
              <td className="px-3 py-2"><div className="font-medium">{a.job_title}</div><div className="text-xs text-slate-500">{a.company_name}{a.origin === "external" ? " · outside JobRadar" : ""}</div></td>
              <td className="px-3 py-2">{a.candidate_label}</td>
              <td className="px-3 py-2">{a.bidder ?? "—"}</td>
              <td className="px-3 py-2"><StatusBadge status={a.status} /></td>
              <td className="px-3 py-2">{a.match_snapshot?.fit_score == null ? "—" : Math.round(a.match_snapshot.fit_score)}</td>
              <td className="px-3 py-2">{a.quality_score == null ? "—" : Math.round(a.quality_score)}</td>
              <td className="whitespace-nowrap px-3 py-2 text-xs">{a.applied_at ? formatDateTime(a.applied_at) : "—"}</td>
              <td className="whitespace-nowrap px-3 py-2 text-xs">{relativeTime(a.updated_at)}</td>
            </tr>
          ))}
        </Table>
      )}
      {openId && (
        <ApplicationDrawer id={openId} items={items} onClose={() => setOpen(null)} canWork={canWork}
          onChanged={() => qc.invalidateQueries({ queryKey: ["team-applications"] })} />
      )}
      {showExternal && <ExternalDialog onClose={() => setShowExternal(false)} onDone={() => { setShowExternal(false); qc.invalidateQueries({ queryKey: ["team-applications"] }); }} />}
    </div>
  );
}

const NEXT: Record<string, string[]> = {
  applied: ["recruiter_response", "screening", "rejected", "withdrawn"],
  recruiter_response: ["screening", "technical_interview", "rejected", "withdrawn"],
  screening: ["technical_interview", "final_interview", "rejected", "withdrawn"],
  technical_interview: ["final_interview", "offer", "rejected", "withdrawn"],
  final_interview: ["offer", "rejected", "withdrawn"],
  offer: ["closed"],
  preparing: ["withdrawn"],
  ready_to_apply: ["withdrawn"],
};

function ApplicationDrawer({ id, items, onClose, canWork, onChanged }: {
  id: number; items: TeamApplication[]; onClose: () => void; canWork: boolean; onChanged: () => void;
}) {
  const team = useTeam();
  const a = items.find((x) => x.id === id);
  const [error, setError] = useState<unknown>(null);
  const [submitting, setSubmitting] = useState(false);
  const [interview, setInterview] = useState({ when: "", kind: "Technical interview" });
  if (!a) return null;
  const move = async (status: string) => {
    setError(null);
    try {
      await api.post(`/work/applications/${a.id}/status`, { status });
      onChanged();
    } catch (e) {
      setError(e);
    }
  };
  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-black/30" onClick={onClose}>
      <aside className="h-full w-full max-w-md overflow-y-auto bg-white p-4 shadow-xl dark:bg-slate-950" onClick={(e) => e.stopPropagation()}
        aria-label="Application details">
        <div className="flex items-start justify-between gap-2">
          <div>
            <h2 className="text-lg font-semibold">{a.job_title}</h2>
            <p className="text-sm text-slate-500">{a.company_name} · {a.candidate_label}</p>
          </div>
          <button className="focus-ring rounded px-2 text-slate-500" onClick={onClose} aria-label="Close">✕</button>
        </div>
        <div className="mt-2 flex flex-wrap gap-1.5">
          <StatusBadge status={a.status} />
          {a.bidder && <Badge tone="blue">Bidder: {a.bidder}</Badge>}
          {a.origin === "external" && <Badge>Outside JobRadar</Badge>}
          {a.duplicate_attempts > 0 && <Badge tone="amber">{a.duplicate_attempts} duplicate attempt(s) blocked</Badge>}
        </div>
        {a.posting_id && <Link className="mt-2 inline-block text-sm text-brand-600 hover:underline" to={`/jobs/${a.posting_id}`}>Open job</Link>}
        {a.submission && (
          <Card className="mt-3" title="Submission">
            <p className="text-sm">{a.submission.method.replace("_", " ")} · {formatDateTime(a.submission.submitted_at)}</p>
            {a.submission.reference && <p className="text-xs text-slate-500">Reference: {a.submission.reference}</p>}
            <p className="text-xs text-slate-500">Confirmed by {team.memberName(a.submission.confirmed_by)}</p>
          </Card>
        )}
        {a.quality?.dimensions && (
          <Card className="mt-3" title={`Quality ${a.quality_score == null ? "" : Math.round(a.quality_score)}`}>
            <ul className="space-y-1 text-xs">
              {Object.entries(a.quality.dimensions).map(([k, d]) => (
                <li key={k}><span className="font-medium capitalize">{k}</span> {Math.round(d.score)} · {d.reason}</li>
              ))}
            </ul>
            {a.quality.override && <p className="mt-1 text-xs text-amber-700">Manager override: {a.quality.override.reason}</p>}
          </Card>
        )}
        {canWork && (
          <div className="mt-3 flex flex-wrap gap-2">
            {a.status === "ready_to_apply" && <Button variant="primary" onClick={() => setSubmitting(true)}>Record submission…</Button>}
            {(NEXT[a.status] ?? []).map((s) => (
              <Button key={s} size="sm" onClick={() => move(s)}>{APPLICATION_LABELS[s]}</Button>
            ))}
          </div>
        )}
        {canWork && a.submission && (
          <Card className="mt-3" title="Schedule an interview">
            <div className="grid grid-cols-2 gap-2">
              <Input type="datetime-local" aria-label="Interview time" value={interview.when} onChange={(e) => setInterview({ ...interview, when: e.target.value })} />
              <Select aria-label="Interview type" value={interview.kind} onChange={(e) => setInterview({ ...interview, kind: e.target.value })}>
                <option>Recruiter screen</option><option>Technical interview</option><option>Final interview</option>
              </Select>
            </div>
            <Button size="sm" className="mt-2" disabled={!interview.when} onClick={async () => {
              setError(null);
              try {
                await api.post(`/applications/${a.id}/interviews`, { scheduled_at: new Date(interview.when).toISOString(), kind: interview.kind });
                onChanged();
              } catch (e) {
                setError(e);
              }
            }}>Add interview</Button>
          </Card>
        )}
        <InlineError error={error} />
        <h3 className="mt-4 text-sm font-semibold">History</h3>
        <ol className="mt-1 space-y-1 text-xs text-slate-600 dark:text-slate-400">
          {a.events.map((e, i) => (
            <li key={i}>
              {formatDateTime(e.at)} · {e.from ? `${APPLICATION_LABELS[e.from] ?? e.from} → ` : ""}{APPLICATION_LABELS[e.to] ?? e.to}
              {" · "}{team.memberName(e.actor_id) === "—" ? "system" : team.memberName(e.actor_id)}{e.note ? ` · ${e.note}` : ""}
            </li>
          ))}
        </ol>
        {a.interviews.length > 0 && (
          <>
            <h3 className="mt-4 text-sm font-semibold">Interviews</h3>
            <ul className="mt-1 text-xs">{a.interviews.map((i) => <li key={i.id}>{formatDateTime(i.scheduled_at)} · {i.kind}</li>)}</ul>
          </>
        )}
        {submitting && <SubmitDialog app={a} onClose={() => setSubmitting(false)} onDone={() => { setSubmitting(false); onChanged(); }} />}
      </aside>
    </div>
  );
}

function ExternalDialog({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const { candidates } = useCandidate();
  const [form, setForm] = useState({ candidate_id: candidates[0]?.id ?? 0, company_name: "", job_title: "", application_url: "", notes: "", submitted: true, method: "employer_site", reference: "" });
  const [error, setError] = useState<unknown>(null);
  return (
    <Modal title="Record an application made outside JobRadar" onClose={onClose}>
      <div className="grid gap-3">
        <Field label="Candidate">
          <Select value={form.candidate_id} onChange={(e) => setForm({ ...form, candidate_id: Number(e.target.value) })}>
            {candidates.map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}
          </Select>
        </Field>
        <Field label="Company"><Input value={form.company_name} onChange={(e) => setForm({ ...form, company_name: e.target.value })} /></Field>
        <Field label="Job title"><Input value={form.job_title} onChange={(e) => setForm({ ...form, job_title: e.target.value })} /></Field>
        <Field label="Application link"><Input value={form.application_url} onChange={(e) => setForm({ ...form, application_url: e.target.value })} /></Field>
        <Field label="Notes"><Textarea rows={2} value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} /></Field>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={form.submitted} onChange={(e) => setForm({ ...form, submitted: e.target.checked })} />
          I confirm it was already submitted
        </label>
        {form.submitted && (
          <div className="grid grid-cols-2 gap-2">
            <Select aria-label="Method" value={form.method} onChange={(e) => setForm({ ...form, method: e.target.value })}>
              <option value="employer_site">Employer site</option><option value="email">Email</option>
              <option value="referral">Referral</option><option value="recruiter">Recruiter</option><option value="other">Other</option>
            </Select>
            <Input aria-label="Reference" placeholder="Confirmation reference" value={form.reference} onChange={(e) => setForm({ ...form, reference: e.target.value })} />
          </div>
        )}
      </div>
      <InlineError error={error} />
      <div className="mt-4 flex justify-end gap-2">
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="primary" disabled={!form.company_name || !form.job_title} onClick={async () => {
          setError(null);
          try {
            await api.post("/work/applications/external", {
              candidate_id: form.candidate_id, company_name: form.company_name, job_title: form.job_title,
              application_url: form.application_url || null, notes: form.notes || null,
              submitted: form.submitted ? { confirmed: true, method: form.method, reference: form.reference || null } : null,
            });
            onDone();
          } catch (e) {
            setError(e);
          }
        }}>Save</Button>
      </div>
    </Modal>
  );
}
