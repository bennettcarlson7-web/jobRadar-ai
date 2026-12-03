import { useEffect } from "react";
import { JobCandidatesPanel } from "../features/TeamPanels";
import { Link, useLocation, useNavigate, useParams } from "react-router";
import { reviewNeighbours } from "../features/reviewQueue";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";
import type { JobDetail, Material } from "../types/api";
import { useCandidate } from "../hooks/useCandidate";
import {
  CONFIDENCE_LABELS,
  DISCOVERY_HELP,
  formatDateTime,
  placeLine,
  formatSalary,
  humanize,
} from "../services/format";
import { Badge, Button, Card, Details, ErrorState, ExternalLink, InlineError, Loading, Notice } from "../components/ui";
import {
  Bar,
  ConfidenceBadge,
  DemoBadge,
  DiscoveryBadge,
  EligibilityBadge,
  EligibilityChecks,
  FitScore,
  PriorityBadge,
} from "../components/badges";

const COMPONENT_LABELS: Record<string, string> = {
  mandatory_skills: "Required skills",
  experience: "Relevant experience",
  seniority: "Seniority",
  domain: "Domain",
  preferred_skills: "Preferred skills",
};

export function JobDetailPage() {
  const { id } = useParams();
  const nav = useNavigate();
  const qc = useQueryClient();
  const { candidateId, candidate, candidates } = useCandidate();
  // Came here from the feed: go back to it with its filters, page and scroll position intact.
  const cameFromApp = useLocation().key !== "default";
  const tz = candidate?.timezone;
  const job = useQuery({
    queryKey: ["job", id, candidateId],
    queryFn: () => api.get<JobDetail>(`/jobs/${id}${candidateId != null ? `?candidate_id=${candidateId}` : ""}`),
  });
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["job", id] });
    qc.invalidateQueries({ queryKey: ["jobs"] });
  };
  const flag = useMutation({
    mutationFn: ({ kind, value }: { kind: "bookmark" | "referral" | "dismiss"; value: boolean }) =>
      api.post(`/jobs/${id}/${kind}`, { candidate_id: candidateId, value }),
    onSuccess: refresh,
  });
  const track = useMutation({
    mutationFn: () => api.post(`/candidates/${candidateId}/applications`, { posting_id: Number(id), status: "shortlisted" }),
    onSuccess: () => {
      refresh();
      qc.invalidateQueries({ queryKey: ["applications"] });
    },
  });
  const tailor = useMutation({
    mutationFn: () =>
      api.post<Material[]>(`/candidates/${candidateId}/tailor`, { posting_id: Number(id), cover_letter: true, use_ai: true }),
    onSuccess: (mats) => {
      qc.invalidateQueries({ queryKey: ["materials"] });
      nav(`/resumes?material=${mats[0]?.id ?? ""}`);
    },
  });
  const nb = reviewNeighbours(Number(id));
  const go = (target: number | null) => target != null && nav(`/jobs/${target}`);
  const notInterested = useMutation({
    mutationFn: () => api.post(`/jobs/${id}/dismiss`, { candidate_id: candidateId, value: true }),
    onSuccess: () => {
      refresh();
      if (nb.next != null) go(nb.next);
      else nav(nb.from ?? "/jobs");
    },
  });
  useEffect(() => {
    // J / K step through the list you came from (ignored while typing).
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null;
      if (e.ctrlKey || e.metaKey || e.altKey || (el && ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName))) return;
      if (e.key === "j" && nb.next != null) nav(`/jobs/${nb.next}`);
      if (e.key === "k" && nb.prev != null) nav(`/jobs/${nb.prev}`);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [nav, nb.next, nb.prev]);
  const rematch = useMutation({
    mutationFn: () => api.post(`/jobs/${id}/rematch`, { candidate_id: candidateId, value: true }),
    onSuccess: refresh,
  });

  if (job.isLoading) return <Loading />;
  if (job.error || !job.data) return <ErrorState error={job.error} onRetry={() => job.refetch()} />;
  const j = job.data;
  const m = j.match;
  const f = j.freshness;
  const r = j.requirements;
  const salary = formatSalary(j.salary);
  const weights = m?.priority_factors?.weights;
  const fitWeights = (m?.components && Object.keys(m.components)) || [];

  return (
    <div className="space-y-4">
      <Link
        to="/jobs"
        className="text-sm text-brand-600 hover:underline"
        onClick={(e) => {
          if (!cameFromApp) return;
          e.preventDefault();
          nav(-1);
        }}
      >
        ← Back
      </Link>
      {(nb.total > 1 || candidateId != null) && (
        <div className="float-right flex flex-wrap items-center gap-2 text-sm" data-testid="review-bar">
          {nb.total > 1 && <span className="text-xs text-slate-500">Job {nb.position} of {nb.total}</span>}
          {nb.prev != null && <Button size="sm" variant="ghost" onClick={() => go(nb.prev)} title="Previous (K)">‹ Previous</Button>}
          {candidateId != null && (
            <Button size="sm" onClick={() => notInterested.mutate()} busy={notInterested.isPending}
                    title="Hide this job and move on">
              Not interested
            </Button>
          )}
          {nb.next != null && <Button size="sm" variant="primary" onClick={() => go(nb.next)} title="Next (J)">Next job ›</Button>}
        </div>
      )}

      <Card>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <h1 className="text-xl font-semibold text-slate-900 dark:text-white">{j.title}</h1>
            <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">
              {j.company.name} · {placeLine(j.workplace_type, j.location)}
              {j.employment_type !== "unknown" && ` · ${humanize(j.employment_type)}`}
              {salary && ` · ${salary}`}
            </p>
            <div className="mt-2 flex flex-wrap gap-1.5">
              <DiscoveryBadge value={f.discovery_class} />
              <ConfidenceBadge value={f.published_confidence} />
              {m && <PriorityBadge value={m.priority_label} />}
              {m && <EligibilityBadge value={m.eligibility} />}
              {j.is_demo && <DemoBadge />}
              {j.status === "closed" && <Badge tone="red">Closed {formatDateTime(f.closed_at, tz)}</Badge>}
            </div>
          </div>
          {m && <FitScore score={m.fit_score} size="lg" label="Fit score" />}
        </div>

        {j.is_demo && (
          <div className="mt-3">
            <Notice tone="amber">Synthetic demo posting generated for testing. It is not a real vacancy.</Notice>
          </div>
        )}

        <div className="mt-4 flex flex-wrap gap-2">
          {j.apply_url && (
            <a
              href={j.apply_url}
              target="_blank"
              rel="noopener noreferrer"
              className="focus-ring rounded-lg bg-brand-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-brand-700"
            >
              Open official application ↗
            </a>
          )}
          {candidateId != null && (
            <>
              {j.application ? (
                <Link to="/applications" className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm dark:border-slate-700">
                  Tracked: {humanize(j.application.status)}
                </Link>
              ) : (
                <Button onClick={() => track.mutate()} busy={track.isPending}>
                  Shortlist & track
                </Button>
              )}
              <Button onClick={() => tailor.mutate()} busy={tailor.isPending}>
                Tailor resume
              </Button>
              {m && (
                <>
                  <Button onClick={() => flag.mutate({ kind: "bookmark", value: !m.bookmarked })}>
                    {m.bookmarked ? "★ Bookmarked" : "☆ Bookmark"}
                  </Button>
                  <Button onClick={() => flag.mutate({ kind: "referral", value: !m.referral_available })}>
                    {m.referral_available ? "Referral available ✓" : "I have a referral"}
                  </Button>
                </>
              )}
            </>
          )}
        </div>
        <InlineError error={track.error ?? tailor.error ?? flag.error ?? rematch.error ?? notInterested.error} />
      </Card>

      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          {candidateId == null ? (
            <Notice>
              {candidates.length ? (
                "Select a candidate at the top to see how well this job fits."
              ) : (
                <>
                  <Link to="/candidates" className="font-medium underline">
                    Upload your CV
                  </Link>{" "}
                  to see how well this job fits you and whether you're eligible.
                </>
              )}
            </Notice>
          ) : !m ? (
            <Card title="Match analysis">
              <p className="text-sm text-slate-500">This job has not been matched for this candidate yet.</p>
              <Button className="mt-2" onClick={() => rematch.mutate()} busy={rematch.isPending}>
                Analyze now
              </Button>
            </Card>
          ) : m.fit_score == null ? (
            <Card title="Match analysis">
              <p className="text-sm text-slate-500">{m.explanation}</p>
            </Card>
          ) : (
            <>
              <Card title="Why this score" action={<span className="text-xs text-slate-400">{m.scoring_version}</span>}>
                <p className="text-sm font-medium text-slate-800 dark:text-slate-200">{m.recommended_action}</p>
                {m.confidence_label && (
                  <p className="mt-1 text-xs text-slate-500" data-testid="confidence">
                    <span className="font-medium">Confidence: {m.confidence_label}</span>
                    {m.confidence_label !== "high" && m.priority_factors?.confidence_reasons?.length
                      ? ` (${m.priority_factors.confidence_reasons.join("; ")})`
                      : " (plenty of evidence on both sides)"}
                    {r?.role_track === "management" && " · Management role"}
                  </p>
                )}
                <div className="mt-3 space-y-2.5">
                  {fitWeights.map((k) => (
                    <div key={k} className="text-sm">
                      <div className="mb-1 flex justify-between">
                        <span>{COMPONENT_LABELS[k] ?? humanize(k)}</span>
                        <span className="tabular-nums text-slate-500">{Math.round((m.components[k] ?? 0) * 100)}%</span>
                      </div>
                      <Bar value={m.components[k] ?? 0} />
                    </div>
                  ))}
                </div>
                <p className="mt-3 text-sm text-slate-600 dark:text-slate-400">{m.explanation}</p>
              </Card>

              <Card title="Skills">
                <div className="space-y-2 text-sm">
                  <SkillRow label="You have" tone="green" items={m.matching_skills} empty="No direct matches" />
                  <SkillRow label="Missing (required)" tone="red" items={m.missing_required} empty="None" />
                  <SkillRow label="Missing (preferred)" tone="slate" items={m.missing_preferred} empty="None" />
                  {m.related_skills.length > 0 && (
                    <div>
                      <div className="mb-1 text-xs font-medium text-slate-500">Related, not identical</div>
                      <ul className="list-disc space-y-0.5 pl-5 text-slate-600 dark:text-slate-400">
                        {m.related_skills.map((rs, i) => (
                          <li key={i}>{rs.note}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              </Card>

              <Card title="Relevant experience">
                {m.evidence.length ? (
                  <ul className="space-y-3 text-sm">
                    {m.evidence.map((e) => (
                      <li key={e.experience_id}>
                        <div className="font-medium">
                          {e.title}, {e.company} <span className="text-xs text-slate-400">relevance {Math.round(e.relevance * 100)}%</span>
                        </div>
                        {e.matched_skills.length > 0 && <div className="text-xs text-slate-500">{e.matched_skills.join(" · ")}</div>}
                        <ul className="mt-1 list-disc pl-5 text-slate-600 dark:text-slate-400">
                          {e.highlights.map((h, i) => (
                            <li key={i}>{h}</li>
                          ))}
                        </ul>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-sm text-slate-500">No approved experience on your profile yet.</p>
                )}
              </Card>

              {m.llm_assessment && (
                <Card title="AI commentary" action={<Badge tone="violet">AI · {m.llm_assessment.verdict}</Badge>}>
                  <p className="text-sm">{m.llm_assessment.summary}</p>
                  <div className="mt-2 grid gap-3 text-sm sm:grid-cols-2">
                    <ListBlock title="Strengths" items={m.llm_assessment.strengths} />
                    <ListBlock title="Concerns" items={m.llm_assessment.concerns} />
                  </div>
                  {m.llm_assessment.questions_to_verify.length > 0 && (
                    <ListBlock title="Verify before applying" items={m.llm_assessment.questions_to_verify} />
                  )}
                  <p className="mt-2 text-xs text-slate-500">
                    {m.llm_assessment.note ?? "AI commentary only; the fit score is computed deterministically."}
                  </p>
                </Card>
              )}
            </>
          )}

          <Card title="Job description">
            {j.description_html ? (
              // description_html is sanitized server-side (allow-list) before it is stored.
              <div className="prose-job text-sm leading-relaxed" dangerouslySetInnerHTML={{ __html: j.description_html }} />
            ) : (
              <pre className="whitespace-pre-wrap font-sans text-sm leading-relaxed">{j.description_text}</pre>
            )}
          </Card>
        </div>

        <div className="space-y-4">
          <JobCandidatesPanel postingId={Number(id)} />
          {m && (
            <Card title="Eligibility">
              <EligibilityChecks checks={m.eligibility_checks} />
              {m.eligibility === "needs_review" && (
                <p className="mt-2 text-xs text-slate-500">Unknown items are not treated as eligible. Confirm them before applying.</p>
              )}
            </Card>
          )}

          {m && m.priority_score != null && (
            <Card title="Application priority" action={<span className="text-lg font-semibold tabular-nums">{Math.round(m.priority_score)}</span>}>
              {m.priority_factors.factors && (
                <div className="space-y-2 text-sm">
                  {Object.entries(m.priority_factors.factors).map(([k, v]) => (
                    <div key={k}>
                      <div className="mb-0.5 flex justify-between">
                        <span>{humanize(k)}</span>
                        <span className="text-xs text-slate-500">
                          {Math.round(v * 100)}%{weights?.[k] != null && ` × ${Math.round(weights[k] * 100)}`}
                        </span>
                      </div>
                      <Bar value={v} tone="bg-sky-500" />
                    </div>
                  ))}
                </div>
              )}
              {m.priority_factors.freshness_note && <p className="mt-2 text-xs text-slate-500">Freshness: {m.priority_factors.freshness_note}</p>}
              {m.priority_factors.preference_notes?.length ? (
                <p className="mt-1 text-xs text-slate-500">Preferences: {m.priority_factors.preference_notes.join("; ")}</p>
              ) : null}
            </Card>
          )}

          {m && m.gaps.length > 0 && (
            <Card title="Qualification gaps">
              <ul className="list-disc space-y-1 pl-5 text-sm text-slate-600 dark:text-slate-400">
                {m.gaps.map((g, i) => (
                  <li key={i}>{g}</li>
                ))}
              </ul>
            </Card>
          )}

          <Card title="Freshness">
            <p className="mb-2 text-xs text-slate-500">{DISCOVERY_HELP[f.discovery_class]}</p>
            <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
              <dt className="text-slate-500">Published</dt>
              <dd>
                {formatDateTime(f.published_at, tz)}{" "}
                <span className="text-xs text-slate-500">({CONFIDENCE_LABELS[f.published_confidence]})</span>
              </dd>
              {f.published_at_source && (
                <>
                  <dt className="text-slate-500">Source field</dt>
                  <dd className="font-mono text-xs">{f.published_at_source}</dd>
                </>
              )}
              <dt className="text-slate-500">First seen</dt>
              <dd>{formatDateTime(f.first_seen_at, tz)}</dd>
              <dt className="text-slate-500">Last verified</dt>
              <dd>{formatDateTime(f.last_verified_at, tz)}</dd>
              {f.source_updated_at && (
                <>
                  <dt className="text-slate-500">Source updated</dt>
                  <dd>{formatDateTime(f.source_updated_at, tz)}</dd>
                </>
              )}
              {f.last_published_at && f.last_published_at !== f.published_at && (
                <>
                  <dt className="text-slate-500">Republished</dt>
                  <dd>{formatDateTime(f.last_published_at, tz)}</dd>
                </>
              )}
            </dl>
            {j.versions.length > 0 && (
              <ol className="mt-3 space-y-1.5 border-l border-slate-200 pl-3 text-xs dark:border-slate-700">
                {j.versions.map((v, i) => (
                  <li key={i}>
                    <span className="font-medium">{humanize(v.change_type)}</span>{" "}
                    <span className="text-slate-500">{formatDateTime(v.observed_at, tz)}</span>
                    {v.changed_fields?.length ? <span className="text-slate-500"> · {v.changed_fields.join(", ")}</span> : null}
                    {v.note && <div className="text-slate-400">{v.note}</div>}
                  </li>
                ))}
              </ol>
            )}
          </Card>

          {(j.duplicates.length > 0 || j.duplicate.reason) && (
            <Card title="Duplicates">
              {j.duplicate.reason && <p className="mb-2 text-sm text-slate-600 dark:text-slate-400">{j.duplicate.reason}</p>}
              {j.duplicate.reposted_from_id && (
                <Link className="text-sm text-brand-600" to={`/jobs/${j.duplicate.reposted_from_id}`}>
                  View original posting
                </Link>
              )}
              {j.duplicate.possible_duplicate_of_id && (
                <Link className="block text-sm text-brand-600" to={`/jobs/${j.duplicate.possible_duplicate_of_id}`}>
                  View possibly duplicate posting
                </Link>
              )}
              <ul className="space-y-1 text-sm">
                {j.duplicates.map((d) => (
                  <li key={d.id}>
                    Also listed via {d.source_kind}: <ExternalLink href={d.apply_url}>link</ExternalLink>
                  </li>
                ))}
              </ul>
            </Card>
          )}

          {r && (
            <Details summary="Extracted requirements">
              <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
                <dt className="text-slate-500">Seniority</dt>
                <dd>{r.seniority ?? "not stated"}</dd>
                <dt className="text-slate-500">Min. years</dt>
                <dd>{r.min_years ?? "not stated"}</dd>
                <dt className="text-slate-500">Remote scope</dt>
                <dd>
                  {humanize(r.remote_scope)}
                  {r.allowed_countries.length ? ` (${r.allowed_countries.join(", ")})` : ""}
                </dd>
                <dt className="text-slate-500">Sponsorship</dt>
                <dd>{r.work_auth.sponsorship ?? "unknown"}</dd>
                <dt className="text-slate-500">Domains</dt>
                <dd>{r.domains.join(", ") || "—"}</dd>
                <dt className="text-slate-500">Extractor</dt>
                <dd className="text-xs">
                  {r.extractor} · {r.extractor_version}
                </dd>
              </dl>
            </Details>
          )}
        </div>
      </div>
    </div>
  );
}

function SkillRow({ label, items, tone, empty }: { label: string; items: string[]; tone: "green" | "red" | "slate"; empty: string }) {
  return (
    <div>
      <div className="mb-1 text-xs font-medium text-slate-500">{label}</div>
      <div className="flex flex-wrap gap-1">
        {items.length ? items.map((s) => <Badge key={s} tone={tone}>{s}</Badge>) : <span className="text-slate-400">{empty}</span>}
      </div>
    </div>
  );
}

function ListBlock({ title, items }: { title: string; items: string[] }) {
  if (!items.length) return null;
  return (
    <div className="mt-2">
      <div className="text-xs font-medium text-slate-500">{title}</div>
      <ul className="list-disc pl-5">
        {items.map((s, i) => (
          <li key={i}>{s}</li>
        ))}
      </ul>
    </div>
  );
}
