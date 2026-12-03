import { useEffect, useState } from "react";
import { Link } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";
import type { JobCandidateMatch, Policy } from "../types/team";
import { useTeam } from "../hooks/useTeam";
import { scoreTone } from "../components/badges";
import { StatusBadge } from "../components/teamUi";
import { Badge, Button, Card, Field, InlineError, Input, Select } from "../components/ui";

/** Job detail: the same vacancy scored independently for every candidate the user may see. */
export function JobCandidatesPanel({ postingId }: { postingId: number }) {
  const team = useTeam();
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["job-matches", postingId],
    queryFn: () => api.get<JobCandidateMatch[]>(`/work/jobs/${postingId}/matches`),
    enabled: team.role === "manager" || team.role === "bidder" || team.role === "reviewer",
  });
  const add = useMutation({
    mutationFn: (candidate_id: number) => api.post("/work/assignments", { candidate_id, posting_id: postingId }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["job-matches", postingId] }),
  });
  if (!q.data || q.data.length < 1) return null;
  return (
    <Card title={`Candidates for this job (${q.data.length})`}>
      <ul className="space-y-2 text-sm" data-testid="job-candidates">
        {q.data.map((m) => (
          <li key={m.candidate_id} className="flex items-start justify-between gap-2">
            <div className="min-w-0">
              <div className="font-medium">{m.label} <span className="text-xs text-slate-400">{m.internal_ref}</span></div>
              <div className="flex flex-wrap gap-1 text-xs text-slate-500">
                <span>{m.priority_label.replace("_", " ")}</span>
                <span>· {m.eligibility.replace("_", " ")}</span>
                {m.confidence_label && <span>· {m.confidence_label} confidence</span>}
              </div>
              <div className="mt-1 flex flex-wrap gap-1">
                {m.application && <StatusBadge status={m.application.status} />}
                {m.assignment && <Badge tone="blue">{m.assignment.status.replace("_", " ")}{m.assignment.bidder_id ? ` · ${team.memberName(m.assignment.bidder_id)}` : ""}</Badge>}
              </div>
            </div>
            <div className="flex shrink-0 flex-col items-end gap-1">
              <span className={`font-semibold ${scoreTone(m.fit_score)}`}>{m.fit_score == null ? "—" : Math.round(m.fit_score)}</span>
              {team.isManager && !m.application && !m.assignment && m.eligibility !== "ineligible" && (
                <Button size="sm" onClick={() => add.mutate(m.candidate_id)}>Add to pool</Button>
              )}
              {m.assignment && <Link className="text-xs text-brand-600 hover:underline" to={team.isManager ? "/assignments" : `/workspace?assignment=${m.assignment.id}`}>Open</Link>}
            </div>
          </li>
        ))}
      </ul>
      <InlineError error={add.error} />
    </Card>
  );
}

/** Settings: the organization's work, review and scoring policies (managers). */
export function PolicyEditor() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["team-policy"], queryFn: () => api.get<Policy>("/team/policy") });
  const [p, setP] = useState<Policy | null>(null);
  useEffect(() => { if (q.data) setP(q.data); }, [q.data]);
  const save = useMutation({
    mutationFn: (body: Policy) => api.put<Policy>("/team/policy", body),
    onSuccess: (data) => { setP(data); qc.setQueryData(["team-policy"], data); },
  });
  if (!p) return null;
  const set = (k: keyof Policy, v: unknown) => setP({ ...p, [k]: v } as Policy);
  const setReview = (k: keyof Policy["review"], v: unknown) => setP({ ...p, review: { ...p.review, [k]: v } });
  const weights = (key: "quality_weights" | "performance_weights") => (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
      {Object.entries(p[key]).map(([k, v]) => (
        <Field key={k} label={k}>
          <Input type="number" min={0} max={100} value={v} onChange={(e) => setP({ ...p, [key]: { ...p[key], [k]: Number(e.target.value) } })} />
        </Field>
      ))}
    </div>
  );
  return (
    <Card title="Team work and quality policy" action={<Button size="sm" variant="primary" busy={save.isPending} onClick={() => save.mutate(p)}>Save policy</Button>}>
      <div className="grid gap-3 sm:grid-cols-4">
        <Field label="Auto-assign new opportunities">
          <Select value={p.auto_assign ? "yes" : "no"} onChange={(e) => set("auto_assign", e.target.value === "yes")}>
            <option value="yes">Yes, to the least-loaded bidder</option><option value="no">No, bidders claim or managers assign</option>
          </Select>
        </Field>
        <Field label="Lowest priority in the pool">
          <Select value={p.pool_min_priority} onChange={(e) => set("pool_min_priority", e.target.value)}>
            <option value="apply_now">Apply now</option><option value="review">Review</option><option value="consider">Consider</option><option value="low">Everything eligible</option>
          </Select>
        </Field>
        <Field label="Claim expires after (hours)"><Input type="number" min={1} value={p.claim_ttl_hours} onChange={(e) => set("claim_ttl_hours", Number(e.target.value))} /></Field>
        <Field label="Flag stale work after (hours)"><Input type="number" min={1} value={p.stale_after_hours} onChange={(e) => set("stale_after_hours", Number(e.target.value))} /></Field>
        <Field label="Max open items per bidder"><Input type="number" min={1} value={p.max_open_per_bidder} onChange={(e) => set("max_open_per_bidder", Number(e.target.value))} /></Field>
        <Field label="Default daily target"><Input type="number" min={1} value={p.daily_target_default} onChange={(e) => set("daily_target_default", Number(e.target.value))} /></Field>
        <Field label="Low-quality threshold"><Input type="number" min={0} max={100} value={p.low_quality_threshold} onChange={(e) => set("low_quality_threshold", Number(e.target.value))} /></Field>
        <Field label="Response cohort (days)"><Input type="number" min={1} value={p.response_cohort_days} onChange={(e) => set("response_cohort_days", Number(e.target.value))} /></Field>
      </div>
      <h3 className="mt-4 text-sm font-semibold">Review policy</h3>
      <div className="mt-2 grid gap-3 sm:grid-cols-5">
        <Field label="Review each bidder's first"><Input type="number" min={0} value={p.review.first_applications} onChange={(e) => setReview("first_applications", Number(e.target.value))} /></Field>
        <Field label="Random sample (%)"><Input type="number" min={0} max={100} value={p.review.sample_percent} onChange={(e) => setReview("sample_percent", Number(e.target.value))} /></Field>
        {([["low_confidence", "Low-confidence matches"], ["missing_mandatory", "Missing mandatory qualifications"], ["after_rejection", "After corrections were requested"]] as const).map(([k, label]) => (
          <label key={k} className="flex items-center gap-2 pt-5 text-sm"><input type="checkbox" checked={p.review[k]} onChange={(e) => setReview(k, e.target.checked)} />{label}</label>
        ))}
      </div>
      <h3 className="mt-4 text-sm font-semibold">Application quality weights (sum to 100)</h3>
      {weights("quality_weights")}
      <h3 className="mt-4 text-sm font-semibold">Bidder performance weights (sum to 100)</h3>
      {weights("performance_weights")}
      <InlineError error={save.error} />
      {save.isSuccess && <p className="mt-2 text-xs text-emerald-600">Saved.</p>}
    </Card>
  );
}
