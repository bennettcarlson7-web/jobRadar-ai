import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";
import { relativeTime } from "../services/format";
import type { AssignmentDetail, TeamApplication, TeamMaterial } from "../types/team";
import { useTeam } from "../hooks/useTeam";
import { FitScore } from "../components/badges";
import { DraftBadge, StatusBadge, SubmitDialog, phaseOf } from "../components/teamUi";
import { Badge, Button, Card, Details, ErrorState, ExternalLink, InlineError, Loading, Notice } from "../components/ui";

const KIND: Record<string, string> = {
  tailored_resume: "Tailored resume",
  cover_letter: "Cover letter",
  screening_answers: "Screening answers",
  outreach_draft: "Recruiter outreach draft",
  interview_prep: "Interview preparation",
};

/** Right-hand panel of the bidder workspace: everything needed to prepare one application. */
export function AssignmentPanel({ id }: { id: number }) {
  const qc = useQueryClient();
  const team = useTeam();
  const q = useQuery({ queryKey: ["assignment", id], queryFn: () => api.get<AssignmentDetail>(`/work/assignments/${id}`) });
  const [submitFor, setSubmitFor] = useState<TeamApplication | null>(null);
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["assignment", id] });
    qc.invalidateQueries({ queryKey: ["workspace"] });
    qc.invalidateQueries({ queryKey: ["assignments"] });
  };
  const act = useMutation({
    mutationFn: async (fn: () => Promise<unknown>) => fn(),
    onSuccess: refresh,
  });
  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const d = q.data;
  const a = d.assignment;
  const app = d.application;
  const mine = a.bidder_id === team.me?.user.id;
  const canWork = d.candidate.permissions.includes("work");
  const canApprove = d.candidate.permissions.includes("approve");
  const run = (fn: () => Promise<unknown>) => act.mutate(fn);
  const open = ["unassigned", "assigned", "claimed", "in_progress", "awaiting_review", "ready_to_apply"].includes(a.status);

  return (
    <div className="space-y-4" data-testid="assignment-panel">
      <Card>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 className="text-lg font-semibold text-slate-900 dark:text-white">{a.title}</h2>
            <p className="text-sm text-slate-600 dark:text-slate-400">
              {a.company} · {a.location || "Location not stated"} · for{" "}
              <span className="font-medium">{d.candidate.label}</span>
              {d.candidate.internal_ref && <span className="text-slate-400"> ({d.candidate.internal_ref})</span>}
            </p>
            <div className="mt-2 flex flex-wrap gap-1.5">
              <StatusBadge status={a.status} kind="assignment" />
              {app && <StatusBadge status={phaseOf(app)} />}
              {a.bidder && <Badge>{a.bidder}</Badge>}
              <Badge tone="slate">
                {a.published_at ? `Published ${relativeTime(a.published_at)}` : `First seen ${relativeTime(a.first_seen_at)}`}
              </Badge>
              {a.due_at && <Badge tone="amber">Due {relativeTime(a.due_at)}</Badge>}
            </div>
          </div>
          <FitScore score={a.fit_score} size="lg" />
        </div>
        <div className="mt-3 flex flex-wrap gap-2">
          {canWork && (a.status === "unassigned" || (a.status === "assigned" && mine)) && (
            <Button variant="primary" busy={act.isPending} onClick={() => run(() => api.post(`/work/assignments/${id}/claim`))}>
              Claim
            </Button>
          )}
          {canWork && mine && ["assigned", "claimed"].includes(a.status) && (
            <Button variant="primary" busy={act.isPending} onClick={() => run(() => api.post(`/work/assignments/${id}/start`))}>
              Start work
            </Button>
          )}
          {a.apply_url && (
            <ExternalLink href={a.apply_url} className="inline-flex items-center rounded-lg border border-slate-300 px-3 py-1.5 text-sm dark:border-slate-700">
              Official application page ↗
            </ExternalLink>
          )}
          {open && (mine || team.isManager) && a.status !== "unassigned" && (
            <Button
              variant="ghost"
              onClick={() => {
                const reason = window.prompt("Why are you releasing this opportunity?");
                if (reason && reason.trim().length >= 3)
                  run(() => api.post(`/work/assignments/${id}/release`, { reason: reason.trim() }));
              }}
            >
              Release
            </Button>
          )}
        </div>
        <InlineError error={act.error} />
      </Card>

      {app && (
        <ApplicationControls app={app} canWork={canWork && (mine || team.isManager)} onSubmit={() => setSubmitFor(app)}
          onChange={refresh} materials={d.materials} />
      )}

      {d.match && (
        <Card title="Why this candidate matches">
          <p className="text-sm text-slate-700 dark:text-slate-300">{d.match.explanation}</p>
          <div className="mt-2 flex flex-wrap gap-1.5 text-xs">
            <Badge tone={d.match.eligibility === "eligible" ? "green" : d.match.eligibility === "ineligible" ? "red" : "amber"}>
              {d.match.eligibility.replace("_", " ")}
            </Badge>
            {d.match.confidence_label && <Badge tone={d.match.confidence_label === "low" ? "amber" : "slate"}>confidence {d.match.confidence_label}</Badge>}
            <Badge>{d.match.priority_label.replace("_", " ")}</Badge>
          </div>
          {d.match.matching_skills.length > 0 && (
            <p className="mt-2 text-sm"><span className="font-medium">Matching skills:</span> {d.match.matching_skills.join(", ")}</p>
          )}
          {d.match.missing_required.length > 0 && (
            <Notice tone="amber">
              <span className="font-medium">Mandatory qualifications not in approved facts:</span>{" "}
              {d.match.missing_required.join(", ")}. Do not claim them; note them honestly or skip this job.
            </Notice>
          )}
          {d.match.gaps.length > 0 && (
            <ul className="mt-2 list-disc pl-5 text-sm text-slate-600 dark:text-slate-400">
              {d.match.gaps.slice(0, 6).map((g) => <li key={g}>{g}</li>)}
            </ul>
          )}
        </Card>
      )}

      <Card
        title="Application materials"
        action={canWork && (
          <div className="flex flex-wrap gap-1.5">
            <Button size="sm" busy={act.isPending} onClick={() => run(() => api.post(`/candidates/${a.candidate_id}/tailor`,
              { posting_id: a.posting_id, cover_letter: true, use_ai: true }))}>
              Generate resume + cover letter
            </Button>
            <Button size="sm" onClick={() => run(() => api.post(`/work/candidates/${a.candidate_id}/materials`,
              { posting_id: a.posting_id, kind: "outreach_draft" }))}>
              Outreach draft
            </Button>
            <Button size="sm" onClick={() => run(() => api.post(`/work/candidates/${a.candidate_id}/materials`,
              { posting_id: a.posting_id, kind: "interview_prep" }))}>
              Interview prep
            </Button>
          </div>
        )}
      >
        {d.recommended_resume && (
          <p className="mb-2 text-sm text-slate-600 dark:text-slate-400">
            Recommended master resume: <span className="font-medium">{d.recommended_resume.name}</span>
          </p>
        )}
        {d.materials.length === 0 ? (
          <p className="text-sm text-slate-500">No materials yet. Generated drafts use only this candidate's approved facts.</p>
        ) : (
          <div className="space-y-2">
            {latestByKind(d.materials).map((m) => (
              <MaterialPreview key={m.id} m={m} canApprove={canApprove} canAttach={!!app && canWork}
                onApprove={(dec) => run(() => api.post(`/materials/${m.id}/${dec}`))}
                onAttach={() => app && run(() => api.patch(`/applications/${app.id}`, { material_id: m.id }))}
                attached={!!app && (app.material_id === m.id || app.cover_letter_id === m.id)} />
            ))}
          </div>
        )}
      </Card>

      <Card title="Job description">
        {d.job.description_html ? (
          <div className="prose-job max-h-[28rem] overflow-y-auto text-sm leading-relaxed" dangerouslySetInnerHTML={{ __html: d.job.description_html }} />
        ) : (
          <pre className="max-h-[28rem] overflow-y-auto whitespace-pre-wrap font-sans text-sm leading-relaxed">{d.job.description_text}</pre>
        )}
      </Card>

      <Details summary={`Activity history (${d.history.length})`}>
        <ul className="space-y-1 text-xs text-slate-600 dark:text-slate-400">
          {d.history.map((h, i) => (
            <li key={i}>{relativeTime(h.at)} · {h.action.replace("_", " ")} · {team.memberName(h.actor_id) === "—" ? "system" : team.memberName(h.actor_id)}</li>
          ))}
        </ul>
      </Details>
      {submitFor && <SubmitDialog app={submitFor} onClose={() => setSubmitFor(null)} onDone={() => { setSubmitFor(null); refresh(); }} />}
    </div>
  );
}

function latestByKind(ms: TeamMaterial[]): TeamMaterial[] {
  const seen = new Map<string, TeamMaterial>();
  for (const m of ms) if (!seen.has(m.kind)) seen.set(m.kind, m); // newest first from the API
  return [...seen.values()];
}

function MaterialPreview({ m, canApprove, canAttach, attached, onApprove, onAttach }: {
  m: TeamMaterial; canApprove: boolean; canAttach: boolean; attached: boolean;
  onApprove: (d: "approve" | "reject") => void; onAttach: () => void;
}) {
  const c = m.content;
  return (
    <details className="rounded-lg border border-slate-200 dark:border-slate-800" data-testid={`material-${m.kind}`}>
      <summary className="flex cursor-pointer flex-wrap items-center gap-2 px-3 py-2 text-sm">
        <span className="font-medium">{KIND[m.kind] ?? m.kind}</span>
        <span className="text-xs text-slate-400">v{m.version}</span>
        <DraftBadge draft={m.status !== "approved"} />
        {m.verification?.passed === false && <Badge tone="red">verification issues</Badge>}
        {attached && <Badge tone="teal">attached</Badge>}
      </summary>
      <div className="space-y-2 border-t border-slate-200 p-3 text-sm dark:border-slate-800">
        {m.kind === "tailored_resume" && (
          <>
            <p>{c.summary}</p>
            <p className="text-xs text-slate-500">Skills: {(c.skills ?? []).join(", ")}</p>
          </>
        )}
        {c.body && <pre className="whitespace-pre-wrap font-sans">{c.body}</pre>}
        {c.answers && (
          <ul className="space-y-1">
            {c.answers.map((x, i) => <li key={i}><span className="font-medium">{x.question}</span> {x.answer}</li>)}
          </ul>
        )}
        {(m.verification?.issues ?? []).length > 0 && (
          <Notice tone="amber">{(m.verification.issues ?? []).join("; ")}</Notice>
        )}
        {m.flagged_gaps.length > 0 && <p className="text-xs text-amber-700">Gaps: {m.flagged_gaps.join("; ")}</p>}
        <div className="flex flex-wrap gap-2">
          {canApprove && m.status !== "approved" && <Button size="sm" variant="primary" onClick={() => onApprove("approve")}>Approve</Button>}
          {canApprove && m.status !== "rejected" && <Button size="sm" onClick={() => onApprove("reject")}>Reject</Button>}
          {canAttach && !attached && ["tailored_resume", "cover_letter"].includes(m.kind) && (
            <Button size="sm" onClick={onAttach}>Use for this application</Button>
          )}
          <a className="text-xs text-brand-600 hover:underline" href={`/api/materials/${m.id}/export?format=pdf`}>PDF</a>
          <a className="text-xs text-brand-600 hover:underline" href={`/api/materials/${m.id}/export?format=docx`}>DOCX</a>
        </div>
        {!canApprove && m.status !== "approved" && (
          <p className="text-xs text-slate-500">A reviewer, manager or the candidate approves drafts before use.</p>
        )}
      </div>
    </details>
  );
}

function ApplicationControls({ app, canWork, onSubmit, onChange, materials }: {
  app: TeamApplication; canWork: boolean; onSubmit: () => void; onChange: () => void; materials: TeamMaterial[];
}) {
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const status = async (s: string) => {
    setBusy(true);
    setError(null);
    try {
      await api.post(`/work/applications/${app.id}/status`, { status: s });
      onChange();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const hasResume = materials.some((m) => m.kind === "tailored_resume");
  return (
    <Card title="Application" action={<span className="text-xs text-slate-500">#{app.id}</span>}>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <StatusBadge status={phaseOf(app)} />
        {app.review_status === "required" && <Badge tone="amber">Review required</Badge>}
        {app.review_status === "changes_requested" && <Badge tone="red">Corrections requested</Badge>}
        {app.review_status === "approved" && <Badge tone="green">Review approved</Badge>}
        {app.quality_score != null && <Badge tone="blue">Quality {Math.round(app.quality_score)}</Badge>}
        {app.submission && <Badge tone="green">Submitted via {app.submission.method.replace("_", " ")}</Badge>}
      </div>
      {(app.quality?.review_reasons ?? []).length > 0 && (
        <p className="mt-2 text-xs text-slate-500">Review because: {(app.quality?.review_reasons ?? []).join("; ")}</p>
      )}
      {canWork && (
        <div className="mt-3 flex flex-wrap gap-2">
          {app.status === "draft" && app.draft_stage !== "awaiting_review" && (
            <Button variant="primary" busy={busy} disabled={!hasResume} title={hasResume ? undefined : "Generate materials first"}
              onClick={() => status("ready_to_apply")}>
              Mark ready (or send for review)
            </Button>
          )}
          {app.status === "ready_to_apply" && <Button variant="primary" onClick={onSubmit}>Record submission…</Button>}
          {["submitted", "confirmed"].includes(app.status) && (
            <>
              <Button size="sm" onClick={() => status("recruiter_response")}>Recruiter responded</Button>
              <Button size="sm" onClick={() => status("rejected")}>Rejected</Button>
            </>
          )}
        </div>
      )}
      <InlineError error={error} />
    </Card>
  );
}
