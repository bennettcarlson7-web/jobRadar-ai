import { useEffect, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";
import type { Candidate, Experience, WorkAuth } from "../types/api";
import { useCandidate } from "../hooks/useCandidate";
import { Badge, Button, Card, Details, ErrorState, Field, InlineError, Input, Loading, Notice, PageHeader, Select, Textarea } from "../components/ui";
import { MailboxPanel } from "../features/MailboxPanel";
import { useSearchParams } from "react-router";
import { CvCard, CvUpload } from "../features/CvUpload";
import { ReadinessCard } from "../features/Readiness";
import { useRematch } from "../hooks/useRematch";

const list = (s: string) => s.split(",").map((x) => x.trim()).filter(Boolean);
const join = (a: string[] | undefined) => (a ?? []).join(", ");
const AUTH_LABELS: Record<WorkAuth["status"], string> = {
  citizen: "Citizen",
  permanent_resident: "Permanent resident",
  work_visa: "Work visa",
  needs_sponsorship: "Needs sponsorship",
};

/** Result of returning from the mailbox OAuth consent screen (?mailbox=connected|denied|expired|error). */
function MailboxNotice() {
  const [params] = useSearchParams();
  const r = params.get("mailbox");
  if (!r) return null;
  const text: Record<string, string> = {
    connected: "Mailbox connected. Recruitment emails will now update your applications.",
    denied: "Mailbox access was not granted. Nothing was connected.",
    expired: "The connection request expired. Please try again.",
    forbidden: "Only the candidate can connect their own mailbox.",
    error: "The mail provider did not complete the connection. Please try again.",
  };
  return <Notice tone={r === "connected" ? "blue" : "amber"}>{text[r] ?? "Mailbox connection finished."}</Notice>;
}

export function CandidatesPage() {
  const { candidateId, candidates, setCandidateId, isLoading } = useCandidate();
  const [creating, setCreating] = useState(false);
  if (isLoading) return <Loading />;
  return (
    <div className="space-y-4">
      <PageHeader
        title="Profile & CV"
        subtitle="Upload your CV and the profile fills itself in. Only approved skills and experience are used for matching and tailoring."
        actions={candidates.length > 0 && <Button onClick={() => setCreating(true)}>New profile</Button>}
      />
      {creating && <CreateCandidate onDone={(id) => { setCreating(false); if (id) setCandidateId(id); }} />}
      {candidates.length === 0 && !creating ? (
        <Card>
          <CvUpload big />
          <p className="mt-3 text-center text-sm text-slate-500">
            No CV at hand?{" "}
            <button type="button" className="text-brand-600 hover:underline" onClick={() => setCreating(true)}>
              Fill in a profile by hand
            </button>
          </p>
        </Card>
      ) : candidateId != null ? (
        <>
          <MailboxNotice />
          <MailboxPanel candidateId={candidateId} />
          <CandidateEditor id={candidateId} />
        </>
      ) : null}
    </div>
  );
}

function CreateCandidate({ onDone }: { onDone: (id?: number) => void }) {
  const qc = useQueryClient();
  const [label, setLabel] = useState("");
  const create = useMutation({
    mutationFn: () => api.post<Candidate>("/candidates", { label, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC" }),
    onSuccess: (c) => {
      qc.invalidateQueries({ queryKey: ["candidates"] });
      onDone(c.id);
    },
  });
  return (
    <Card title="New profile">
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          create.mutate();
        }}
      >
        <Field label="Profile name" hint="An internal label, e.g. “Backend roles”." className="min-w-60 flex-1">
          <Input required value={label} onChange={(e) => setLabel(e.target.value)} />
        </Field>
        <Button type="submit" variant="primary" busy={create.isPending}>Create</Button>
        <Button variant="ghost" onClick={() => onDone()}>Cancel</Button>
      </form>
      <InlineError error={create.error} />
    </Card>
  );
}

function CandidateEditor({ id }: { id: number }) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["candidate", id], queryFn: () => api.get<Candidate>(`/candidates/${id}`) });
  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["candidate", id] });
    qc.invalidateQueries({ queryKey: ["candidates"] });
    qc.invalidateQueries({ queryKey: ["readiness", id] });
  };
  const rematch = useRematch();
  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const c = q.data;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-lg font-semibold">{c.label}</h2>
        {c.is_demo && <Badge tone="violet">Synthetic demo</Badge>}
        <div className="flex-1" />
        <Button onClick={() => rematch.mutate(id)} busy={rematch.isPending}>Re-run matching</Button>
        {rematch.isPending && rematch.progress && (
          <span className="text-xs text-slate-500">{rematch.progress.done} of {rematch.progress.total} jobs…</span>
        )}
        {rematch.data && !rematch.isPending && <span className="text-xs text-slate-500">{rematch.data.matched} jobs re-scored</span>}
      </div>
      <InlineError error={rematch.error} />
      <ReadinessCard candidateId={c.id} />
      <CvCard candidateId={c.id} />
      <ProfileForm c={c} onSaved={invalidate} />
      <SkillsCard c={c} onChange={invalidate} />
      <ExperienceCard c={c} onChange={invalidate} />
    </div>
  );
}

function ProfileForm({ c, onSaved }: { c: Candidate; onSaved: () => void }) {
  const init = () => ({
    label: c.label,
    full_name: c.full_name ?? "",
    email: c.contact?.email ?? "",
    phone: c.contact?.phone ?? "",
    links: join(c.contact?.links),
    headline: c.headline ?? "",
    summary: c.summary ?? "",
    years_experience: c.years_experience?.toString() ?? "",
    current_country: c.current_country ?? "",
    current_city: c.current_city ?? "",
    timezone: c.timezone,
    desired_roles: join(c.desired_roles),
    target_seniority: join(c.target_seniority),
    industries: join(c.industries),
    preferred_countries: join(c.preferred_countries),
    work_arrangements: c.work_arrangements,
    role_tracks: [...(c.role_tracks ?? ["ic"])] as string[],
    employment_types: c.employment_types,
    salary_min: c.salary_min?.toString() ?? "",
    salary_currency: c.salary_currency ?? "",
    required_technologies: join(c.required_technologies),
    excluded_technologies: join(c.excluded_technologies),
    excluded_companies: join(c.excluded_companies),
    alert_min_priority: String(c.alert_min_priority),
    digest_min_priority: String(c.digest_min_priority),
    ch_email: c.channels?.email ?? "",
    ch_telegram: c.channels?.telegram_chat_id ?? "",
    ch_slack: !!c.channels?.slack,
  });
  const [f, setF] = useState(init);
  const [auths, setAuths] = useState<WorkAuth[]>(c.work_authorizations ?? []);
  useEffect(() => {
    setF(init());
    setAuths(c.work_authorizations ?? []);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [c.id, c.updated_at]);
  const upd = (k: keyof ReturnType<typeof init>) => (e: { target: { value: string } }) => setF((s) => ({ ...s, [k]: e.target.value }));
  const toggleIn = (k: "work_arrangements" | "employment_types" | "role_tracks", v: string) =>
    setF((s) => ({ ...s, [k]: s[k].includes(v) ? s[k].filter((x) => x !== v) : [...s[k], v] }));

  const save = useMutation({
    mutationFn: () =>
      api.patch(`/candidates/${c.id}`, {
        label: f.label,
        full_name: f.full_name || null,
        contact: { email: f.email || undefined, phone: f.phone || undefined, links: list(f.links) },
        headline: f.headline || null,
        summary: f.summary || null,
        years_experience: f.years_experience === "" ? null : Number(f.years_experience),
        current_country: f.current_country || null,
        current_city: f.current_city || null,
        timezone: f.timezone,
        desired_roles: list(f.desired_roles),
        target_seniority: list(f.target_seniority).map((x) => x.toLowerCase()),
        industries: list(f.industries),
        preferred_countries: list(f.preferred_countries).map((x) => x.toUpperCase()),
        work_arrangements: f.work_arrangements,
        role_tracks: f.role_tracks.length ? f.role_tracks : ["ic"],
        employment_types: f.employment_types,
        work_authorizations: auths,
        salary_min: f.salary_min === "" ? null : Number(f.salary_min),
        salary_currency: f.salary_currency || null,
        required_technologies: list(f.required_technologies),
        excluded_technologies: list(f.excluded_technologies),
        excluded_companies: list(f.excluded_companies),
        alert_min_priority: Number(f.alert_min_priority),
        digest_min_priority: Number(f.digest_min_priority),
        channels: { email: f.ch_email || undefined, telegram_chat_id: f.ch_telegram || undefined, slack: f.ch_slack },
      }),
    onSuccess: onSaved,
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate();
  };

  return (
    <form onSubmit={submit}>
      <Card title="Profile and preferences">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <Field label="Profile name"><Input required value={f.label} onChange={upd("label")} /></Field>
          <Field label="Headline"><Input value={f.headline} onChange={upd("headline")} placeholder="Senior Backend Engineer" /></Field>
          <Field label="Years of experience"><Input type="number" min={0} max={60} step={0.5} value={f.years_experience} onChange={upd("years_experience")} /></Field>
          <Field label="Desired roles" hint="Comma separated"><Input value={f.desired_roles} onChange={upd("desired_roles")} /></Field>
          <Field label="Target seniority" hint="intern, junior, mid, senior, staff, principal"><Input value={f.target_seniority} onChange={upd("target_seniority")} /></Field>
          <Field label="Industries"><Input value={f.industries} onChange={upd("industries")} /></Field>
          <Field label="Current country" hint="2-letter code, e.g. US"><Input maxLength={2} value={f.current_country} onChange={upd("current_country")} /></Field>
          <Field label="Preferred countries" hint="e.g. US, CA"><Input value={f.preferred_countries} onChange={upd("preferred_countries")} /></Field>
          <Field label="Time zone" hint="IANA name, e.g. Europe/Berlin"><Input required value={f.timezone} onChange={upd("timezone")} /></Field>
        </div>
        <div className="mt-3 flex flex-wrap gap-6 text-sm">
          <fieldset>
            <legend className="mb-1 font-medium">Work arrangement</legend>
            {["remote", "hybrid", "onsite"].map((v) => (
              <label key={v} className="mr-3 inline-flex items-center gap-1.5">
                <input type="checkbox" checked={f.work_arrangements.includes(v)} onChange={() => toggleIn("work_arrangements", v)} /> {v}
              </label>
            ))}
          </fieldset>
          <fieldset>
            <legend className="mb-1 font-medium">Role type</legend>
            {([["ic", "Individual contributor"], ["management", "Management"]] as const).map(([v, label]) => (
              <label key={v} className="mr-3 inline-flex items-center gap-1.5">
                <input type="checkbox" checked={f.role_tracks.includes(v)} onChange={() => toggleIn("role_tracks", v)} /> {label}
              </label>
            ))}
          </fieldset>
          <fieldset>
            <legend className="mb-1 font-medium">Employment type</legend>
            {["full_time", "part_time", "contract", "internship", "temporary"].map((v) => (
              <label key={v} className="mr-3 inline-flex items-center gap-1.5">
                <input type="checkbox" checked={f.employment_types.includes(v)} onChange={() => toggleIn("employment_types", v)} /> {v.replace("_", " ")}
              </label>
            ))}
          </fieldset>
        </div>

        <div className="mt-4 scroll-mt-20" id="work-authorization">
          <div className="mb-1 text-sm font-medium">Work authorization</div>
          <p className="mb-2 text-xs text-slate-500">
            Never read from resumes. Jobs restricted to countries you have no authorization for are flagged, not assumed eligible.
          </p>
          <div className="space-y-2">
            {auths.map((a, i) => (
              <div key={i} className="flex gap-2">
                <Input
                  className="w-20"
                  aria-label="Country code"
                  maxLength={2}
                  value={a.country}
                  onChange={(e) => setAuths(auths.map((x, j) => (j === i ? { ...x, country: e.target.value.toUpperCase() } : x)))}
                />
                <Select
                  className="w-56"
                  aria-label="Authorization status"
                  value={a.status}
                  onChange={(e) => setAuths(auths.map((x, j) => (j === i ? { ...x, status: e.target.value as WorkAuth["status"] } : x)))}
                >
                  {Object.entries(AUTH_LABELS).map(([k, v]) => (
                    <option key={k} value={k}>{v}</option>
                  ))}
                </Select>
                <Button variant="ghost" onClick={() => setAuths(auths.filter((_, j) => j !== i))}>Remove</Button>
              </div>
            ))}
            <Button size="sm" onClick={() => setAuths([...auths, { country: "", status: "citizen" }])}>+ Add country</Button>
          </div>
        </div>

        <div className="mt-4 space-y-2">
          <Details summary="Salary, technologies and exclusions">
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              <Field label="Minimum salary (yearly)"><Input type="number" min={0} value={f.salary_min} onChange={upd("salary_min")} /></Field>
              <Field label="Currency"><Input value={f.salary_currency} onChange={upd("salary_currency")} placeholder="USD" /></Field>
              <Field label="Must-use technologies"><Input value={f.required_technologies} onChange={upd("required_technologies")} /></Field>
              <Field label="Excluded technologies" hint="Jobs requiring these become ineligible"><Input value={f.excluded_technologies} onChange={upd("excluded_technologies")} /></Field>
              <Field label="Excluded companies"><Input value={f.excluded_companies} onChange={upd("excluded_companies")} /></Field>
            </div>
          </Details>
          <Details summary="Personal details (never sent to AI providers)">
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              <Field label="Full name"><Input value={f.full_name} onChange={upd("full_name")} /></Field>
              <Field label="Email"><Input type="email" value={f.email} onChange={upd("email")} /></Field>
              <Field label="Phone"><Input value={f.phone} onChange={upd("phone")} /></Field>
              <Field label="City"><Input value={f.current_city} onChange={upd("current_city")} /></Field>
              <Field label="Links" hint="Comma separated"><Input value={f.links} onChange={upd("links")} /></Field>
            </div>
            <Field label="Summary" className="mt-3"><Textarea rows={3} value={f.summary} onChange={upd("summary")} /></Field>
          </Details>
          <Details summary="Alerts and notification channels">
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              <Field label="Immediate alert at priority ≥"><Input type="number" min={0} max={100} value={f.alert_min_priority} onChange={upd("alert_min_priority")} /></Field>
              <Field label="Digest at priority ≥"><Input type="number" min={0} max={100} value={f.digest_min_priority} onChange={upd("digest_min_priority")} /></Field>
              <Field label="Alert email"><Input type="email" value={f.ch_email} onChange={upd("ch_email")} /></Field>
              <Field label="Telegram chat ID"><Input value={f.ch_telegram} onChange={upd("ch_telegram")} /></Field>
              <label className="flex items-center gap-2 self-end pb-2 text-sm">
                <input type="checkbox" checked={f.ch_slack} onChange={(e) => setF((s) => ({ ...s, ch_slack: e.target.checked }))} /> Slack
              </label>
            </div>
            <p className="mt-2 text-xs text-slate-500">In-app alerts are always on. External channels also need server configuration (see Settings).</p>
          </Details>
        </div>
        <div className="mt-4 flex items-center gap-3">
          <Button type="submit" variant="primary" busy={save.isPending}>Save profile</Button>
          {save.isSuccess && <span className="text-sm text-emerald-600">Saved. Re-run matching to update scores.</span>}
        </div>
        <InlineError error={save.error} />
      </Card>
    </form>
  );
}

function SkillsCard({ c, onChange }: { c: Candidate; onChange: () => void }) {
  const [skill, setSkill] = useState("");
  const [years, setYears] = useState("");
  const add = useMutation({
    mutationFn: () => api.post(`/candidates/${c.id}/skills`, { skill, years: years === "" ? null : Number(years), approved: true }),
    onSuccess: () => {
      setSkill("");
      setYears("");
      onChange();
    },
  });
  const patch = useMutation({
    mutationFn: ({ sid, approved }: { sid: number; approved: boolean }) => api.patch(`/candidates/${c.id}/skills/${sid}`, { approved }),
    onSuccess: onChange,
  });
  const del = useMutation({ mutationFn: (sid: number) => api.del(`/candidates/${c.id}/skills/${sid}`), onSuccess: onChange });
  const pending = c.skills.filter((s) => !s.approved).length;
  return (
    <Card title={`Skills (${c.skills.length})`} action={pending > 0 && <Badge tone="amber">{pending} awaiting approval</Badge>}>
      <div className="flex flex-wrap gap-1.5">
        {c.skills.length === 0 && <span className="text-sm text-slate-500">No skills yet. Upload your CV above, or add them here.</span>}
        {c.skills.map((s) => (
          <span
            key={s.id}
            title={s.evidence ?? undefined}
            className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-sm ${
              s.approved ? "border-emerald-300 bg-emerald-50 dark:border-emerald-900 dark:bg-emerald-950" : "border-dashed border-amber-400"
            }`}
          >
            {s.skill}
            {s.years != null && <span className="text-xs text-slate-500">{s.years}y</span>}
            <button
              type="button"
              className="text-xs text-slate-500 hover:text-brand-600"
              onClick={() => patch.mutate({ sid: s.id, approved: !s.approved })}
              aria-label={s.approved ? `Unapprove ${s.skill}` : `Approve ${s.skill}`}
            >
              {s.approved ? "✓" : "approve"}
            </button>
            <button type="button" className="text-xs text-slate-400 hover:text-rose-600" aria-label={`Delete ${s.skill}`} onClick={() => del.mutate(s.id)}>
              ×
            </button>
          </span>
        ))}
      </div>
      <form
        className="mt-3 flex flex-wrap gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          add.mutate();
        }}
      >
        <Input className="w-48" placeholder="Skill, e.g. Kubernetes" required value={skill} onChange={(e) => setSkill(e.target.value)} />
        <Input className="w-24" type="number" min={0} max={50} step={0.5} placeholder="Years" value={years} onChange={(e) => setYears(e.target.value)} />
        <Button type="submit" busy={add.isPending}>Add skill</Button>
      </form>
      <InlineError error={add.error ?? patch.error ?? del.error} />
    </Card>
  );
}

const emptyExp = { company: "", title: "", start_date: "", end_date: "", is_current: false, industry: "", bullets: "", technologies: "" };

function ExperienceCard({ c, onChange }: { c: Candidate; onChange: () => void }) {
  const [editing, setEditing] = useState<number | "new" | null>(null);
  const [form, setForm] = useState(emptyExp);
  const startEdit = (e?: Experience) => {
    setEditing(e ? e.id : "new");
    setForm(
      e
        ? {
            company: e.company,
            title: e.title,
            start_date: e.start_date ?? "",
            end_date: e.end_date ?? "",
            is_current: e.is_current,
            industry: e.industry ?? "",
            bullets: e.bullets.join("\n"),
            technologies: e.technologies.join(", "),
          }
        : emptyExp,
    );
  };
  const body = () => ({
    company: form.company,
    title: form.title,
    start_date: form.start_date || null,
    end_date: form.is_current ? null : form.end_date || null,
    is_current: form.is_current,
    industry: form.industry || null,
    bullets: form.bullets.split("\n").map((b) => b.trim()).filter(Boolean),
    technologies: list(form.technologies),
    approved: true,
  });
  const save = useMutation({
    mutationFn: () =>
      editing === "new" ? api.post(`/candidates/${c.id}/experiences`, body()) : api.patch(`/candidates/${c.id}/experiences/${editing}`, body()),
    onSuccess: () => {
      setEditing(null);
      onChange();
    },
  });
  const approve = useMutation({
    mutationFn: (e: Experience) => api.patch(`/candidates/${c.id}/experiences/${e.id}`, { approved: !e.approved }),
    onSuccess: onChange,
  });
  const del = useMutation({ mutationFn: (eid: number) => api.del(`/candidates/${c.id}/experiences/${eid}`), onSuccess: onChange });
  const upd = (k: keyof typeof emptyExp) => (e: { target: { value: string } }) => setForm((s) => ({ ...s, [k]: e.target.value }));

  return (
    <Card title={`Work experience (${c.experiences.length})`} action={<Button size="sm" onClick={() => startEdit()}>Add experience</Button>}>
      {editing != null && (
        <form
          className="mb-4 grid gap-3 rounded-lg border border-slate-200 p-3 sm:grid-cols-2 dark:border-slate-800"
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate();
          }}
        >
          <Field label="Title"><Input required value={form.title} onChange={upd("title")} /></Field>
          <Field label="Company"><Input required value={form.company} onChange={upd("company")} /></Field>
          <Field label="Start (YYYY-MM)"><Input pattern="\d{4}(-\d{2})?" value={form.start_date} onChange={upd("start_date")} /></Field>
          <Field label="End (YYYY-MM)">
            <Input pattern="\d{4}(-\d{2})?" disabled={form.is_current} value={form.end_date} onChange={upd("end_date")} />
          </Field>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={form.is_current} onChange={(e) => setForm((s) => ({ ...s, is_current: e.target.checked }))} /> Current role
          </label>
          <Field label="Industry"><Input value={form.industry} onChange={upd("industry")} /></Field>
          <Field label="Achievements (one per line)" className="sm:col-span-2">
            <Textarea rows={4} value={form.bullets} onChange={upd("bullets")} />
          </Field>
          <Field label="Technologies" hint="Comma separated" className="sm:col-span-2">
            <Input value={form.technologies} onChange={upd("technologies")} />
          </Field>
          <div className="flex gap-2 sm:col-span-2">
            <Button type="submit" variant="primary" busy={save.isPending}>Save (approved)</Button>
            <Button variant="ghost" onClick={() => setEditing(null)}>Cancel</Button>
          </div>
          <div className="sm:col-span-2"><InlineError error={save.error} /></div>
        </form>
      )}
      {c.experiences.length === 0 ? (
        <p className="text-sm text-slate-500">No experience yet. Upload your CV above, or add roles here.</p>
      ) : (
        <ul className="divide-y divide-slate-200 dark:divide-slate-800">
          {c.experiences.map((e) => (
            <li key={e.id} className="py-3 text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{e.title}</span>
                <span className="text-slate-500">· {e.company}</span>
                <span className="text-xs text-slate-400">
                  {e.start_date ?? "?"} – {e.is_current ? "present" : e.end_date ?? "?"}
                </span>
                {e.approved ? <Badge tone="green">Approved</Badge> : <Badge tone="amber">Not approved: ignored by matching</Badge>}
                <div className="flex-1" />
                <Button size="sm" variant="ghost" onClick={() => approve.mutate(e)}>{e.approved ? "Unapprove" : "Approve"}</Button>
                <Button size="sm" variant="ghost" onClick={() => startEdit(e)}>Edit</Button>
                <Button size="sm" variant="ghost" onClick={() => del.mutate(e.id)}>Delete</Button>
              </div>
              {e.bullets.length > 0 && (
                <ul className="mt-1 list-disc pl-5 text-slate-600 dark:text-slate-400">
                  {e.bullets.map((b, i) => <li key={i}>{b}</li>)}
                </ul>
              )}
              {e.technologies.length > 0 && <p className="mt-1 text-xs text-slate-500">{e.technologies.join(" · ")}</p>}
            </li>
          ))}
        </ul>
      )}
      <InlineError error={approve.error ?? del.error} />
    </Card>
  );
}
