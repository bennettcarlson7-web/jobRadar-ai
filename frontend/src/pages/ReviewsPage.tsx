import { useState } from "react";
import { Link } from "react-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";
import { relativeTime } from "../services/format";
import type { TeamApplication } from "../types/team";
import { useTeam } from "../hooks/useTeam";
import { StatusBadge } from "../components/teamUi";
import { Badge, Button, Card, Empty, ErrorState, Field, InlineError, Input, Loading, PageHeader, Textarea, cx } from "../components/ui";

type State = "pending" | "low_quality" | "done";

/** Reviewers and managers approve applications, request corrections, or (managers) override quality scores. */
export function ReviewsPage() {
  const team = useTeam();
  const qc = useQueryClient();
  const [state, setState] = useState<State>("pending");
  const [selected, setSelected] = useState<number | null>(null);
  const q = useQuery({ queryKey: ["reviews", state], queryFn: () => api.get<TeamApplication[]>(`/work/reviews?state=${state}`) });
  const items = q.data ?? [];
  const current = items.find((a) => a.id === selected) ?? items[0];

  return (
    <div>
      <PageHeader title="Quality reviews" subtitle="Applications selected by the review policy, plus low-quality submissions." />
      <div className="mb-3 inline-flex rounded-lg border border-slate-300 p-0.5 text-sm dark:border-slate-700" role="tablist">
        {([["pending", "Awaiting review"], ["low_quality", "Low quality"], ["done", "Reviewed"]] as [State, string][]).map(([k, label]) => (
          <button key={k} role="tab" aria-selected={state === k} onClick={() => { setState(k); setSelected(null); }}
            className={cx("focus-ring rounded-md px-2.5 py-1", state === k && "bg-brand-600 text-white")}>{label}</button>
        ))}
      </div>
      {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} /> : items.length === 0 ? (
        <Empty title="Nothing to review" />
      ) : (
        <div className="grid gap-4 lg:grid-cols-[minmax(0,20rem)_minmax(0,1fr)]">
          <ul className="space-y-1.5">
            {items.map((a) => (
              <li key={a.id}>
                <button onClick={() => setSelected(a.id)} data-testid="review-item"
                  className={cx("focus-ring w-full rounded-lg border p-2.5 text-left text-sm",
                    current?.id === a.id ? "border-brand-500 bg-brand-50 dark:bg-brand-700/20" : "border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900")}>
                  <div className="font-medium">{a.job_title}</div>
                  <div className="text-xs text-slate-500">{a.company_name} · {a.candidate_label} · {a.bidder ?? "no bidder"}</div>
                  <div className="mt-1 text-xs text-slate-500">updated {relativeTime(a.updated_at)}</div>
                </button>
              </li>
            ))}
          </ul>
          {current && <ReviewPanel key={current.id} a={current} canOverride={team.isManager}
            onDone={() => { qc.invalidateQueries({ queryKey: ["reviews"] }); setSelected(null); }} />}
        </div>
      )}
    </div>
  );
}

function ReviewPanel({ a, canOverride, onDone }: { a: TeamApplication; canOverride: boolean; onDone: () => void }) {
  const [comments, setComments] = useState("");
  const [score, setScore] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const send = async (decision: "approve" | "request_changes" | "override") => {
    setBusy(true);
    setError(null);
    try {
      await api.post(`/work/applications/${a.id}/review`, {
        decision, comments: comments || null, score: decision === "override" ? Number(score) : null,
      });
      onDone();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const snap = a.match_snapshot;
  return (
    <Card>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold">{a.job_title}</h2>
          <p className="text-sm text-slate-500">{a.company_name} · candidate {a.candidate_label} · bidder {a.bidder ?? "—"}</p>
        </div>
        <StatusBadge status={a.status} />
      </div>
      {(a.quality?.review_reasons ?? []).length > 0 && (
        <p className="mt-2 text-sm"><span className="font-medium">Selected for review:</span> {(a.quality?.review_reasons ?? []).join("; ")}</p>
      )}
      {snap && (
        <p className="mt-2 text-sm text-slate-600 dark:text-slate-400">
          Fit {snap.fit_score == null ? "—" : Math.round(snap.fit_score)} · eligibility {snap.eligibility ?? "—"} · confidence {snap.confidence_label ?? "—"}
          {snap.missing_required?.length ? ` · missing: ${snap.missing_required.join(", ")}` : ""}
        </p>
      )}
      {a.quality?.dimensions && (
        <div className="mt-3">
          <div className="text-sm font-medium">Quality {a.quality_score == null ? "" : Math.round(a.quality_score)}</div>
          <ul className="mt-1 space-y-0.5 text-xs text-slate-600 dark:text-slate-400">
            {Object.entries(a.quality.dimensions).map(([k, d]) => <li key={k}><span className="capitalize">{k}</span>: {Math.round(d.score)} · {d.reason}</li>)}
          </ul>
        </div>
      )}
      {a.last_review && (
        <p className="mt-2 text-xs text-slate-500">Last review: {a.last_review.decision.replace("_", " ")} by {a.last_review.reviewer} · {a.last_review.comments}</p>
      )}
      <div className="mt-3 flex flex-wrap gap-2 text-sm">
        {a.posting_id && <Link className="text-brand-600 hover:underline" to={`/jobs/${a.posting_id}`}>Open job</Link>}
        {a.material_id && <a className="text-brand-600 hover:underline" href={`/api/materials/${a.material_id}/export?format=pdf`}>Resume (PDF)</a>}
        {a.cover_letter_id && <a className="text-brand-600 hover:underline" href={`/api/materials/${a.cover_letter_id}/export?format=pdf`}>Cover letter (PDF)</a>}
        {a.duplicate_attempts > 0 && <Badge tone="amber">{a.duplicate_attempts} duplicate attempts</Badge>}
      </div>
      <Field label="Comments" className="mt-3" hint="Required when requesting corrections or overriding.">
        <Textarea rows={3} value={comments} onChange={(e) => setComments(e.target.value)} />
      </Field>
      <div className="mt-3 flex flex-wrap items-end gap-2">
        <Button variant="primary" busy={busy} onClick={() => send("approve")}>Approve</Button>
        <Button busy={busy} onClick={() => send("request_changes")}>Request corrections</Button>
        {canOverride && (
          <>
            <Input type="number" min={0} max={100} aria-label="Corrected score" placeholder="Score" className="w-24" value={score} onChange={(e) => setScore(e.target.value)} />
            <Button variant="ghost" busy={busy} disabled={!score} onClick={() => send("override")}>Override score</Button>
          </>
        )}
      </div>
      <InlineError error={error} />
    </Card>
  );
}
