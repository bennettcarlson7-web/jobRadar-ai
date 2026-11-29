import { useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";
import type { Candidate, Material, ResumeContent, ResumeDocument, ResumeVersion } from "../types/api";
import { useCandidate } from "../hooks/useCandidate";
import { formatDateTime, humanize } from "../services/format";
import { Badge, Button, Card, Empty, ErrorState, Field, InlineError, Input, Loading, Notice, PageHeader, Select, Textarea, cx } from "../components/ui";
import { NeedCandidate } from "../components/NeedCandidate";

export function ResumesPage() {
  const { candidateId, isLoading } = useCandidate();
  const [params, setParams] = useSearchParams();
  const materialId = params.get("material");
  if (isLoading) return <Loading />;
  if (candidateId == null) return <NeedCandidate />;
  return (
    <div className="space-y-4">
      <PageHeader title="Resume manager" subtitle="Import resumes, curate master versions and review tailored materials." />
      {materialId && <MaterialView id={Number(materialId)} onClose={() => setParams({})} />}
      <Materials candidateId={candidateId} onOpen={(id) => setParams({ material: String(id) })} />
      <Documents candidateId={candidateId} />
      <Versions candidateId={candidateId} />
    </div>
  );
}

// --- Documents --------------------------------------------------------------------------------

function Documents({ candidateId }: { candidateId: number }) {
  const qc = useQueryClient();
  const fileRef = useRef<HTMLInputElement>(null);
  const docs = useQuery({ queryKey: ["documents", candidateId], queryFn: () => api.get<ResumeDocument[]>(`/candidates/${candidateId}/documents`) });
  const upload = useMutation({
    mutationFn: (f: File) => api.upload<ResumeDocument>(`/candidates/${candidateId}/documents`, f),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["documents", candidateId] }),
  });
  const [review, setReview] = useState<number | null>(null);
  return (
    <Card
      title="Uploaded resumes"
      action={
        <>
          <input
            ref={fileRef}
            type="file"
            accept=".pdf,.docx,.txt,.md,.json"
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) upload.mutate(f);
              e.target.value = "";
            }}
          />
          <Button size="sm" variant="primary" onClick={() => fileRef.current?.click()} busy={upload.isPending}>
            Upload resume
          </Button>
        </>
      }
    >
      <p className="mb-3 text-xs text-slate-500">PDF, DOCX, TXT or JSON (JSON Resume), up to 5 MB. The original file is kept unchanged; extracted items are a draft until you approve them.</p>
      <InlineError error={upload.error} />
      {docs.isLoading ? (
        <Loading />
      ) : docs.error ? (
        <ErrorState error={docs.error} />
      ) : !docs.data?.length ? (
        <Empty title="No resumes uploaded yet" />
      ) : (
        <ul className="divide-y divide-slate-200 dark:divide-slate-800">
          {docs.data.map((d) => (
            <li key={d.id} className="py-2 text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{d.filename}</span>
                <Badge>{d.kind.toUpperCase()}</Badge>
                <Badge tone={d.review_status === "applied" ? "green" : "amber"}>{d.review_status === "applied" ? "Reviewed" : "Awaiting review"}</Badge>
                <span className="text-xs text-slate-500">{formatDateTime(d.uploaded_at)}</span>
                <div className="flex-1" />
                <a className="text-xs text-brand-600 hover:underline" href={`/api/candidates/${candidateId}/documents/${d.id}/original`}>
                  Download original
                </a>
                <Button size="sm" onClick={() => setReview(review === d.id ? null : d.id)}>
                  {review === d.id ? "Close review" : "Review extraction"}
                </Button>
              </div>
              {review === d.id && <DraftReview candidateId={candidateId} doc={d} onApplied={() => setReview(null)} />}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function DraftReview({ candidateId, doc, onApplied }: { candidateId: number; doc: ResumeDocument; onApplied: () => void }) {
  const qc = useQueryClient();
  const d = doc.extraction;
  const [skills, setSkills] = useState<number[]>(() => d?.skills.map((_, i) => i) ?? []);
  const [exps, setExps] = useState<number[]>(() => d?.experiences.map((_, i) => i) ?? []);
  const [fields, setFields] = useState<string[]>(["headline", "summary", "years_experience"]);
  const [versionName, setVersionName] = useState("");
  const [category, setCategory] = useState("general");
  const apply = useMutation({
    mutationFn: () =>
      api.post(`/candidates/${candidateId}/documents/${doc.id}/apply`, {
        profile_fields: fields,
        skills,
        experiences: exps,
        create_resume_version: versionName.trim() || null,
        version_category: category,
      }),
    onSuccess: () => {
      qc.invalidateQueries();
      onApplied();
    },
  });
  if (!d) return <p className="mt-2 text-sm text-slate-500">No extraction available.</p>;
  const tog = (list: number[], set: (v: number[]) => void, i: number) => set(list.includes(i) ? list.filter((x) => x !== i) : [...list, i]);
  return (
    <div className="mt-3 space-y-3 rounded-lg bg-slate-50 p-3 dark:bg-slate-800/50">
      {d.warnings.map((w, i) => <Notice key={i} tone="amber">{w}</Notice>)}
      <div>
        <div className="mb-1 text-xs font-medium text-slate-500">Profile fields to copy</div>
        {(["full_name", "contact", "headline", "summary", "years_experience"] as const).map((k) => (
          <label key={k} className="mr-4 inline-flex items-center gap-1.5 text-sm">
            <input type="checkbox" checked={fields.includes(k)} onChange={() => setFields(fields.includes(k) ? fields.filter((x) => x !== k) : [...fields, k])} />
            {humanize(k)}
            <span className="max-w-48 truncate text-xs text-slate-500">
              {k === "contact" ? "" : String((d as Record<string, unknown>)[k] ?? "—")}
            </span>
          </label>
        ))}
      </div>
      <div>
        <div className="mb-1 text-xs font-medium text-slate-500">Skills ({skills.length}/{d.skills.length} selected)</div>
        <div className="flex flex-wrap gap-1.5">
          {d.skills.map((s, i) => (
            <label key={i} title={s.evidence} className={cx("inline-flex cursor-pointer items-center gap-1 rounded-md border px-2 py-0.5 text-sm", skills.includes(i) ? "border-brand-500" : "border-slate-300 opacity-60 dark:border-slate-700")}>
              <input type="checkbox" className="sr-only" checked={skills.includes(i)} onChange={() => tog(skills, setSkills, i)} />
              {s.skill}
            </label>
          ))}
        </div>
      </div>
      <div>
        <div className="mb-1 text-xs font-medium text-slate-500">Experience</div>
        {d.experiences.length === 0 && <p className="text-sm text-slate-500">None recognized; add roles on the Profiles page.</p>}
        {d.experiences.map((e, i) => (
          <label key={i} className="mb-2 flex gap-2 text-sm">
            <input type="checkbox" checked={exps.includes(i)} onChange={() => tog(exps, setExps, i)} />
            <span>
              <span className="font-medium">{e.title || "(no title)"}</span> · {e.company || "(no company)"}{" "}
              <span className="text-xs text-slate-500">{e.start_date ?? "?"} – {e.is_current ? "present" : e.end_date ?? "?"}</span>
              <ul className="list-disc pl-5 text-xs text-slate-600 dark:text-slate-400">
                {e.bullets.slice(0, 4).map((b, j) => <li key={j}>{b}</li>)}
              </ul>
            </span>
          </label>
        ))}
      </div>
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Also create a master resume (optional)">
          <Input value={versionName} onChange={(e) => setVersionName(e.target.value)} placeholder="e.g. Backend" />
        </Field>
        <Field label="Category">
          <Select value={category} onChange={(e) => setCategory(e.target.value)}>
            {["general", "backend", "ai", "platform", "fullstack", "domain"].map((c) => <option key={c}>{c}</option>)}
          </Select>
        </Field>
        <Button variant="primary" onClick={() => apply.mutate()} busy={apply.isPending}>Approve selected</Button>
      </div>
      <p className="text-xs text-slate-500">Approved items become verified evidence for matching. You can still edit them on the Profiles page.</p>
      <InlineError error={apply.error} />
    </div>
  );
}

// --- Master versions --------------------------------------------------------------------------

function Versions({ candidateId }: { candidateId: number }) {
  const qc = useQueryClient();
  const versions = useQuery({ queryKey: ["versions", candidateId], queryFn: () => api.get<ResumeVersion[]>(`/candidates/${candidateId}/resume-versions`) });
  const cand = useQuery({ queryKey: ["candidate", candidateId], queryFn: () => api.get<Candidate>(`/candidates/${candidateId}`) });
  const [editing, setEditing] = useState<ResumeVersion | "new" | null>(null);
  const del = useMutation({
    mutationFn: (id: number) => api.del(`/candidates/${candidateId}/resume-versions/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["versions", candidateId] }),
  });
  return (
    <Card title="Master resume versions" action={<Button size="sm" onClick={() => setEditing("new")}>New version</Button>}>
      <p className="mb-3 text-xs text-slate-500">Each version is a curated selection of your approved facts for one role family. Tailoring picks the best one per job.</p>
      {editing && cand.data && (
        <VersionForm candidate={cand.data} version={editing === "new" ? null : editing} onDone={() => setEditing(null)} />
      )}
      {versions.isLoading ? (
        <Loading />
      ) : !versions.data?.length ? (
        <Empty title="No master resumes yet">Create one to enable tailoring.</Empty>
      ) : (
        <ul className="divide-y divide-slate-200 dark:divide-slate-800">
          {versions.data.map((v) => (
            <li key={v.id} className="flex flex-wrap items-center gap-2 py-2 text-sm">
              <span className="font-medium">{v.name}</span>
              <Badge>{v.category}</Badge>
              <span className="text-xs text-slate-500">{v.skills.length} skills · {v.experience_ids.length} roles</span>
              <div className="flex-1" />
              <Button size="sm" variant="ghost" onClick={() => setEditing(v)}>Edit</Button>
              <Button size="sm" variant="ghost" onClick={() => del.mutate(v.id)}>Delete</Button>
            </li>
          ))}
        </ul>
      )}
      <InlineError error={del.error} />
    </Card>
  );
}

function VersionForm({ candidate, version, onDone }: { candidate: Candidate; version: ResumeVersion | null; onDone: () => void }) {
  const qc = useQueryClient();
  const approvedSkills = candidate.skills.filter((s) => s.approved).map((s) => s.skill);
  const approvedExps = candidate.experiences.filter((e) => e.approved);
  const [name, setName] = useState(version?.name ?? "");
  const [category, setCategory] = useState(version?.category ?? "general");
  const [summary, setSummary] = useState(version?.summary ?? "");
  const [skills, setSkills] = useState<string[]>(version?.skills ?? approvedSkills);
  const [expIds, setExpIds] = useState<number[]>(version?.experience_ids ?? approvedExps.map((e) => e.id));
  const [education, setEducation] = useState((version?.education ?? []).join("\n"));
  const save = useMutation({
    mutationFn: () => {
      const body = { name, category, summary, skills, experience_ids: expIds, education: education.split("\n").map((x) => x.trim()).filter(Boolean), certifications: version?.certifications ?? [] };
      return version
        ? api.put(`/candidates/${candidate.id}/resume-versions/${version.id}`, body)
        : api.post(`/candidates/${candidate.id}/resume-versions`, body);
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["versions", candidate.id] });
      onDone();
    },
  });
  return (
    <form
      className="mb-4 grid gap-3 rounded-lg border border-slate-200 p-3 sm:grid-cols-2 dark:border-slate-800"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <Field label="Name"><Input required value={name} onChange={(e) => setName(e.target.value)} /></Field>
      <Field label="Category">
        <Select value={category} onChange={(e) => setCategory(e.target.value)}>
          {["general", "backend", "ai", "platform", "fullstack", "domain"].map((c) => <option key={c}>{c}</option>)}
        </Select>
      </Field>
      <Field label="Summary" className="sm:col-span-2"><Textarea rows={3} value={summary} onChange={(e) => setSummary(e.target.value)} /></Field>
      <div className="sm:col-span-2">
        <div className="mb-1 text-sm font-medium">Skills (approved only)</div>
        <div className="flex flex-wrap gap-2 text-sm">
          {approvedSkills.map((s) => (
            <label key={s} className="inline-flex items-center gap-1">
              <input type="checkbox" checked={skills.includes(s)} onChange={() => setSkills(skills.includes(s) ? skills.filter((x) => x !== s) : [...skills, s])} /> {s}
            </label>
          ))}
          {approvedSkills.length === 0 && <span className="text-slate-500">Approve skills on the Profiles page first.</span>}
        </div>
      </div>
      <div className="sm:col-span-2">
        <div className="mb-1 text-sm font-medium">Roles (approved only)</div>
        {approvedExps.map((e) => (
          <label key={e.id} className="mr-4 inline-flex items-center gap-1 text-sm">
            <input type="checkbox" checked={expIds.includes(e.id)} onChange={() => setExpIds(expIds.includes(e.id) ? expIds.filter((x) => x !== e.id) : [...expIds, e.id])} />
            {e.title} · {e.company}
          </label>
        ))}
      </div>
      <Field label="Education (one per line)" className="sm:col-span-2"><Textarea rows={2} value={education} onChange={(e) => setEducation(e.target.value)} /></Field>
      <div className="flex gap-2 sm:col-span-2">
        <Button type="submit" variant="primary" busy={save.isPending}>Save version</Button>
        <Button variant="ghost" onClick={onDone}>Cancel</Button>
      </div>
      <div className="sm:col-span-2"><InlineError error={save.error} /></div>
    </form>
  );
}

// --- Materials --------------------------------------------------------------------------------

function Materials({ candidateId, onOpen }: { candidateId: number; onOpen: (id: number) => void }) {
  const mats = useQuery({ queryKey: ["materials", candidateId], queryFn: () => api.get<Material[]>(`/candidates/${candidateId}/materials`) });
  return (
    <Card title="Tailored application materials">
      {mats.isLoading ? (
        <Loading />
      ) : mats.error ? (
        <ErrorState error={mats.error} />
      ) : !mats.data?.length ? (
        <Empty title="Nothing tailored yet">
          Open a job in the <Link className="text-brand-600" to="/jobs">feed</Link> and choose “Tailor resume”.
        </Empty>
      ) : (
        <ul className="divide-y divide-slate-200 dark:divide-slate-800">
          {mats.data.map((m) => (
            <li key={m.id} className="flex flex-wrap items-center gap-2 py-2 text-sm">
              <span className="font-medium">{humanize(m.kind)}</span>
              {m.posting_id && <Link className="text-xs text-brand-600" to={`/jobs/${m.posting_id}`}>job #{m.posting_id}</Link>}
              <MaterialStatus m={m} />
              <span className="text-xs text-slate-500">{formatDateTime(m.created_at)} · {m.generator === "llm" ? "AI-assisted" : "rule-based"}</span>
              <div className="flex-1" />
              <Button size="sm" onClick={() => onOpen(m.id)}>Open</Button>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function MaterialStatus({ m }: { m: Material }) {
  return (
    <>
      <Badge tone={m.status === "approved" ? "green" : m.status === "rejected" ? "red" : "amber"}>{humanize(m.status)}</Badge>
      {m.verification.passed === false && <Badge tone="red">Verification issues</Badge>}
    </>
  );
}

function MaterialView({ id, onClose }: { id: number; onClose: () => void }) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["material", id], queryFn: () => api.get<Material>(`/materials/${id}`) });
  const decide = useMutation({
    mutationFn: (d: "approve" | "reject") => api.post<Material>(`/materials/${id}/${d}`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["material", id] });
      qc.invalidateQueries({ queryKey: ["materials"] });
    },
  });
  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <ErrorState error={q.error} />;
  const m = q.data;
  const draft = m.status !== "approved";
  return (
    <Card
      title={<span className="flex items-center gap-2">{humanize(m.kind)} <MaterialStatus m={m} /></span>}
      action={<Button size="sm" variant="ghost" onClick={onClose}>Close</Button>}
    >
      {draft && (
        <Notice tone="amber">
          Draft: exports are watermarked “not approved for external use” until you approve. JobRadar never sends materials anywhere.
        </Notice>
      )}
      {m.verification.issues && m.verification.issues.length > 0 && (
        <div className="mt-3 rounded-lg border border-rose-200 p-3 text-sm dark:border-rose-900">
          <div className="font-medium text-rose-700 dark:text-rose-400">Verification issues (must be resolved before approval)</div>
          <ul className="mt-1 list-disc pl-5">{m.verification.issues.map((x, i) => <li key={i}>{x}</li>)}</ul>
        </div>
      )}
      {m.flagged_gaps.length > 0 && (
        <div className="mt-3 rounded-lg border border-amber-200 p-3 text-sm dark:border-amber-900">
          <div className="font-medium text-amber-800 dark:text-amber-300">Missing qualifications (not added to your resume)</div>
          <ul className="mt-1 list-disc pl-5">{m.flagged_gaps.map((x, i) => <li key={i}>{x}</li>)}</ul>
        </div>
      )}

      <div className="mt-4">
        {m.kind === "tailored_resume" ? (
          <div className="grid gap-4 md:grid-cols-2">
            <ResumeColumn title="Master (original)" c={m.original} />
            <ResumeColumn title="Tailored for this job" c={m.content} compare={m.original} />
          </div>
        ) : m.kind === "cover_letter" ? (
          <pre className="whitespace-pre-wrap rounded-lg bg-slate-50 p-3 font-sans text-sm dark:bg-slate-800">{m.content.body}</pre>
        ) : (
          <ul className="space-y-3 text-sm">
            {m.content.answers?.map((a, i) => (
              <li key={i} className="rounded-lg border border-slate-200 p-3 dark:border-slate-800">
                <div className="font-medium">{a.question}</div>
                <div className={cx("mt-1", a.needs_input && "text-amber-700 dark:text-amber-400")}>{a.answer}</div>
                {a.source && <div className="mt-1 text-xs text-slate-500">Source: {a.source}</div>}
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="mt-4 flex flex-wrap items-center gap-2">
        <Button variant="primary" onClick={() => decide.mutate("approve")} busy={decide.isPending} disabled={m.status === "approved"}>
          Approve for use
        </Button>
        <Button onClick={() => decide.mutate("reject")} disabled={m.status === "rejected"}>Reject</Button>
        <a className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm dark:border-slate-700" href={`/api/materials/${m.id}/export?format=docx`}>
          Download DOCX{draft && " (draft)"}
        </a>
        <a className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm dark:border-slate-700" href={`/api/materials/${m.id}/export?format=pdf`}>
          Download PDF{draft && " (draft)"}
        </a>
      </div>
      <InlineError error={decide.error} />
    </Card>
  );
}

function ResumeColumn({ title, c, compare }: { title: string; c: ResumeContent; compare?: ResumeContent }) {
  const changed = (a: unknown, b: unknown) => compare && JSON.stringify(a) !== JSON.stringify(b);
  return (
    <div className="rounded-lg border border-slate-200 p-3 text-sm dark:border-slate-800">
      <div className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">{title}</div>
      <div className={cx("rounded p-1", changed(c.summary, compare?.summary) && "bg-emerald-50 dark:bg-emerald-950/40")}>
        <div className="text-xs font-medium text-slate-500">Summary</div>
        <p>{c.summary || "—"}</p>
      </div>
      <div className={cx("mt-2 rounded p-1", changed(c.skills, compare?.skills) && "bg-emerald-50 dark:bg-emerald-950/40")}>
        <div className="text-xs font-medium text-slate-500">Skills{compare ? " (reordered by relevance)" : ""}</div>
        <p>{c.skills?.join(", ") || "—"}</p>
      </div>
      <div className="mt-2">
        <div className="text-xs font-medium text-slate-500">Experience{compare ? " (bullets reordered; wording unchanged)" : ""}</div>
        {c.experience?.map((e) => (
          <div key={e.experience_id} className="mt-1">
            <div className="font-medium">{e.title}, {e.company}</div>
            <ul className="list-disc pl-5 text-slate-600 dark:text-slate-400">{e.bullets.map((b, i) => <li key={i}>{b}</li>)}</ul>
          </div>
        ))}
      </div>
    </div>
  );
}
