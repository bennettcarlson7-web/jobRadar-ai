import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";
import type { Health, SettingsResponse, Source } from "../types/api";
import { formatDateTime, humanize, relativeTime } from "../services/format";
import { Badge, Button, Card, Details, ErrorState, Field, InlineError, Input, Loading, Notice, PageHeader } from "../components/ui";
import { useTeam } from "../hooks/useTeam";
import { PolicyEditor } from "../features/TeamPanels";
import { StatusBadge } from "./WatchlistPage";

export function SettingsPage() {
  const team = useTeam();
  const health = useQuery({ queryKey: ["health"], queryFn: () => api.get<Health>("/system/health"), refetchInterval: 30_000 });
  const sources = useQuery({ queryKey: ["sources"], queryFn: () => api.get<Source[]>("/sources"), refetchInterval: 30_000 });
  const settings = useQuery({ queryKey: ["settings"], queryFn: () => api.get<SettingsResponse>("/settings") });
  const h = health.data;
  return (
    <div className="space-y-4">
      <PageHeader title="Settings and source health" />
      {team.isManager && <PolicyEditor />}
      {health.isLoading ? (
        <Loading />
      ) : health.error || !h ? (
        <ErrorState error={health.error} onRetry={() => health.refetch()} />
      ) : (
        <div className="grid gap-4 md:grid-cols-3">
          <Card title="System">
            <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
              <dt className="text-slate-500">Mode</dt><dd>{h.mode.env} · {h.mode.auth_mode} auth</dd>
              <dt className="text-slate-500">Network</dt><dd>{h.mode.platform === "vercel" ? "Vercel" : h.mode.local_only ? `local only (${h.mode.bind})` : h.mode.bind}</dd>
              <dt className="text-slate-500">Database</dt><dd>{h.mode.database}</dd>
              <dt className="text-slate-500">Scheduler</dt><dd>{h.mode.platform === "vercel" ? "Vercel Cron" : h.mode.scheduler_in_api ? "in API process" : "separate worker"}</dd>
              <dt className="text-slate-500">Open jobs</dt><dd>{h.postings.open}</dd>
              <dt className="text-slate-500">Analysis</dt><dd>{h.postings.pending_analysis} pending · {h.postings.analysis_failed} failed</dd>
            </dl>
          </Card>
          <Card title="AI">
            <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
              <dt className="text-slate-500">Provider</dt><dd>{h.ai.provider}{h.ai.model && ` · ${h.ai.model}`}</dd>
              <dt className="text-slate-500">Embeddings</dt><dd>{h.ai.embedding_provider}</dd>
              <dt className="text-slate-500">Tokens today</dt><dd>{h.ai.budget.tokens_today.toLocaleString()} / {h.ai.budget.daily_token_budget.toLocaleString()}</dd>
              <dt className="text-slate-500">Month cost</dt><dd>${h.ai.budget.cost_month_usd.toFixed(2)} / ${h.ai.budget.monthly_cost_cap_usd.toFixed(2)}</dd>
            </dl>
            {h.ai.note && <p className="mt-2 text-xs text-slate-500">{h.ai.note}</p>}
          </Card>
          <Card title="Collection (24h)">
            <div className="flex flex-wrap gap-1.5">
              {Object.entries(h.sources.by_status).map(([k, v]) => <Badge key={k} tone={k === "healthy" ? "green" : k === "failing" ? "red" : k === "degraded" ? "amber" : "slate"}>{v} {humanize(k)}</Badge>)}
            </div>
            <p className="mt-2 text-sm">
              Runs: {h.runs_24h.success ?? 0} succeeded, {h.runs_24h.failed ?? 0} failed
            </p>
            <p className="mt-1 text-xs text-slate-500">
              Channels configured on the server: {(["email", "telegram", "slack"] as const).filter((c) => h.channels[c]).join(", ") || "none (in-app only)"}
            </p>
          </Card>
        </div>
      )}

      <Card title="Source health">
        {sources.isLoading ? (
          <Loading />
        ) : sources.error ? (
          <ErrorState error={sources.error} />
        ) : !sources.data?.filter((s) => s.kind !== "manual").length ? (
          <p className="text-sm text-slate-500">No sources configured.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-slate-500">
                <tr><th className="pb-1">Company</th><th>Source</th><th>Status</th><th>Last success</th><th>Failures</th><th>Next poll</th><th>Last error</th></tr>
              </thead>
              <tbody>
                {sources.data.filter((s) => s.kind !== "manual").map((s) => (
                  <tr key={s.id} className="border-t border-slate-100 dark:border-slate-800">
                    <td className="py-1.5">{s.company_name}</td>
                    <td className="font-mono text-xs">{s.kind}:{s.board_token || s.feed_url}</td>
                    <td><StatusBadge status={s.status} /></td>
                    <td>{s.last_success_at ? relativeTime(s.last_success_at) : "never"}</td>
                    <td className="tabular-nums">{s.consecutive_failures}</td>
                    <td className="text-xs">{s.enabled ? formatDateTime(s.next_poll_at) : "disabled"}</td>
                    <td className="max-w-xs truncate text-xs text-rose-600" title={s.last_error ?? undefined}>{s.last_error ?? ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card title="Matching and alerts">
        {settings.isLoading ? <Loading /> : settings.error || !settings.data ? <ErrorState error={settings.error} /> : <SettingsEditor data={settings.data} />}
      </Card>

      <DemoControls />
    </div>
  );
}

const DESCRIPTIONS: Record<string, string> = {
  "matching.weights": "Fit score weights (must sum to 1).",
  "priority.weights": "Application priority weights (must sum to 1).",
  "priority.thresholds": "Priority bands: apply_now > review > consider.",
  "priority.referral_bonus": "Points added when you have a referral.",
  "matching.llm_review_min_fit": "Minimum fit for an optional AI review.",
  "matching.retrieval_min_similarity": "Minimum embedding similarity for retrieval.",
  "ai.daily_token_budget": "Daily token budget for AI calls.",
  "ai.monthly_cost_cap_usd": "Monthly AI spend cap in USD.",
  "ai.llm_extraction_enabled": "Use AI to refine job requirement extraction.",
  "ai.llm_review_enabled": "Use AI to comment on strong matches.",
  "alerts.digest_hours": "Hours between digest notifications.",
  "retention.closed_job_days": "Delete closed jobs after N days (0 = keep).",
  "retention.raw_payload_days": "Drop raw source payloads after N days.",
  "retention.resume_documents_days": "Delete uploaded resumes after N days (0 = keep).",
};

function SettingsEditor({ data }: { data: SettingsResponse }) {
  const keys = Object.keys(data.values);
  const main = keys.filter((k) => k.startsWith("matching.weights") || k.startsWith("priority."));
  const rest = keys.filter((k) => !main.includes(k));
  return (
    <div className="space-y-4">
      {main.map((k) => <SettingRow key={k} k={k} value={data.values[k]} def={data.defaults[k]} />)}
      <Details summary="AI, retention and other settings">
        <div className="space-y-4">{rest.map((k) => <SettingRow key={k} k={k} value={data.values[k]} def={data.defaults[k]} />)}</div>
      </Details>
    </div>
  );
}

function SettingRow({ k, value, def }: { k: string; value: unknown; def: unknown }) {
  const qc = useQueryClient();
  const [draft, setDraft] = useState<unknown>(value);
  useEffect(() => setDraft(value), [value]);
  const save = useMutation({
    mutationFn: (v: unknown) => api.put(`/settings/${k}`, v),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["settings"] }),
  });
  const dirty = JSON.stringify(draft) !== JSON.stringify(value);
  let editor;
  if (draft && typeof draft === "object") {
    const obj = draft as Record<string, number>;
    const sum = Object.values(obj).reduce((a, b) => a + Number(b), 0);
    editor = (
      <div className="flex flex-wrap items-end gap-2">
        {Object.entries(obj).map(([sk, sv]) => (
          <Field key={sk} label={humanize(sk)} className="w-32">
            <Input type="number" step="0.01" value={sv} onChange={(e) => setDraft({ ...obj, [sk]: e.target.value === "" ? 0 : Number(e.target.value) })} />
          </Field>
        ))}
        {k.endsWith(".weights") && <span className={`pb-2 text-xs ${Math.abs(sum - 1) > 0.001 ? "text-rose-600" : "text-slate-500"}`}>sum {sum.toFixed(2)}</span>}
      </div>
    );
  } else if (typeof draft === "boolean") {
    editor = (
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={draft} onChange={(e) => setDraft(e.target.checked)} /> enabled
      </label>
    );
  } else {
    editor = <Input className="w-40" type="number" value={String(draft)} onChange={(e) => setDraft(Number(e.target.value))} />;
  }
  return (
    <div>
      <div className="text-sm font-medium">{k}</div>
      <div className="mb-1 text-xs text-slate-500">{DESCRIPTIONS[k] ?? ""}</div>
      {editor}
      <div className="mt-1 flex gap-2">
        <Button size="sm" variant="primary" disabled={!dirty} busy={save.isPending} onClick={() => save.mutate(draft)}>Save</Button>
        {JSON.stringify(value) !== JSON.stringify(def) && <Button size="sm" variant="ghost" onClick={() => save.mutate(def)}>Reset to default</Button>}
      </div>
      <InlineError error={save.error} />
    </div>
  );
}

function DemoControls() {
  const qc = useQueryClient();
  const seed = useMutation({ mutationFn: () => api.post("/demo/seed"), onSuccess: () => qc.invalidateQueries() });
  const sim = useMutation({
    mutationFn: (action: string) => api.post<{ action: string; title?: string }>("/demo/simulate", { action }),
    onSuccess: () => qc.invalidateQueries(),
  });
  return (
    <Card title="Synthetic demo data">
      <Notice tone="amber">
        Demo companies end in “(Demo)”, every demo job is labelled “Synthetic demo” and links to example.com. They are never real vacancies.
      </Notice>
      <div className="mt-3 flex flex-wrap gap-2">
        <Button onClick={() => seed.mutate()} busy={seed.isPending}>Load demo data</Button>
        {[
          ["new", "Publish a new job"],
          ["update", "Update a job"],
          ["repost", "Repost a job"],
          ["close", "Close a job"],
          ["reset", "Reset demo boards"],
        ].map(([a, label]) => (
          <Button key={a} onClick={() => sim.mutate(a)} busy={sim.isPending && sim.variables === a}>{label}</Button>
        ))}
      </div>
      {sim.data && <p className="mt-2 text-sm text-slate-600 dark:text-slate-400">Simulated: {sim.data.action}{sim.data.title ? ` — ${sim.data.title}` : ""}. Boards were polled.</p>}
      <InlineError error={seed.error ?? sim.error} />
    </Card>
  );
}
