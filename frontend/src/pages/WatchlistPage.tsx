import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";
import type { Adapters, Company, Source, SourceRun } from "../types/api";
import { formatDateTime, relativeTime } from "../services/format";
import { Badge, Button, Card, Details, Empty, ErrorState, Field, InlineError, Input, Loading, PageHeader, Select } from "../components/ui";

type TestResult = { ok: boolean; error?: string; count?: number; with_publication_time?: number; sample?: { title: string; location: string; published_at: string | null }[] };

export function StatusBadge({ status }: { status: string }) {
  const tone = status === "healthy" ? "green" : status === "degraded" ? "amber" : status === "failing" ? "red" : "slate";
  return <Badge tone={tone}>{status.replace("_", " ")}</Badge>;
}

const KINDS = [
  ["greenhouse", "Greenhouse", "Board token (from boards.greenhouse.io/<token>)"],
  ["lever", "Lever", "Site name (from jobs.lever.co/<site>)"],
  ["ashby", "Ashby", "Job board name (from jobs.ashbyhq.com/<name>)"],
  ["rss", "RSS / Atom feed", "Feed URL"],
] as const;

export function WatchlistPage() {
  const qc = useQueryClient();
  const companies = useQuery({ queryKey: ["companies"], queryFn: () => api.get<Company[]>("/companies") });
  const adapters = useQuery({ queryKey: ["adapters"], queryFn: () => api.get<Adapters>("/sources/adapters") });
  const [adding, setAdding] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const bulk = useMutation({
    mutationFn: (file: File) => api.upload<{ companies_created: number; sources_added: number; errors: { row: number; error: string }[] }>("/companies/import", file),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["companies"] }),
  });
  const runAll = useMutation({
    mutationFn: () => api.post<{ sources: number; failed: number; remaining: number }>("/sources/run-all"),
    onSuccess: () => {
      for (const key of ["companies", "jobs", "dashboard", "alerts"]) qc.invalidateQueries({ queryKey: [key] });
    },
  });

  return (
    <div className="space-y-4">
      <PageHeader
        title="Employer watchlist"
        subtitle="Companies and the official job-board APIs or feeds JobRadar polls on a schedule. Check all now to poll them immediately."
        actions={
          <>
            <input
              ref={fileRef}
              type="file"
              accept=".csv,.json"
              className="hidden"
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) bulk.mutate(file);
                e.target.value = "";
              }}
            />
            <Button onClick={() => runAll.mutate()} busy={runAll.isPending}>Check all now</Button>
            <Button onClick={() => fileRef.current?.click()} busy={bulk.isPending}>Bulk import CSV/JSON</Button>
            <Button variant="primary" onClick={() => setAdding(true)}>Add company</Button>
          </>
        }
      />
      {(runAll.data || runAll.error) && (
        <Card>
          <p className="text-sm">
            {runAll.error
              ? `Check failed: ${(runAll.error as Error).message}`
              : `Checked ${runAll.data!.sources} source${runAll.data!.sources === 1 ? "" : "s"}` +
                (runAll.data!.failed ? ` (${runAll.data!.failed} failed)` : "") +
                (runAll.data!.remaining ? `. ${runAll.data!.remaining} more still to check: run it again.` : ".")}
          </p>
        </Card>
      )}
      {bulk.data && (
        <Card>
          <p className="text-sm">
            Imported {bulk.data.companies_created} companies and {bulk.data.sources_added} sources.
            {bulk.data.errors.length > 0 && ` ${bulk.data.errors.length} rows had errors:`}
          </p>
          {bulk.data.errors.length > 0 && (
            <ul className="mt-1 list-disc pl-5 text-sm text-rose-600">
              {bulk.data.errors.slice(0, 10).map((e) => <li key={e.row}>Row {e.row}: {e.error}</li>)}
            </ul>
          )}
        </Card>
      )}
      <InlineError error={bulk.error} />
      <Details summary="CSV format">
        <pre className="overflow-x-auto text-xs">name,website,careers_url,industry,headquarters,priority,ats,board,feed_url,region,poll_minutes{"\n"}Example Co,https://example.com,,Fintech,Berlin,2,greenhouse,exampleco,,,15</pre>
      </Details>
      {adding && <AddCompany onDone={() => setAdding(false)} />}

      {companies.isLoading ? (
        <Loading />
      ) : companies.error ? (
        <ErrorState error={companies.error} onRetry={() => companies.refetch()} />
      ) : !companies.data?.length ? (
        <Empty title="No employers yet">Add a company with its Greenhouse, Lever or Ashby board to start monitoring.</Empty>
      ) : (
        <div className="space-y-3">
          {companies.data.map((c) => <CompanyCard key={c.id} c={c} />)}
        </div>
      )}

      {adapters.data && (
        <Card title="Sources not yet available">
          <ul className="space-y-1 text-sm">
            {adapters.data.planned.map((p) => (
              <li key={p.kind}>
                <span className="font-medium capitalize">{p.kind}</span> <span className="text-slate-500">— {p.reason}</span>
              </li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-slate-500">JobRadar only uses official APIs, authorized feeds and permitted public data.</p>
        </Card>
      )}
    </div>
  );
}

function AddCompany({ onDone }: { onDone: () => void }) {
  const qc = useQueryClient();
  const [f, setF] = useState({ name: "", website: "", industry: "", headquarters: "", priority: "1", kind: "greenhouse", board: "", region: "global", poll: "15" });
  const upd = (k: keyof typeof f) => (e: { target: { value: string } }) => setF((s) => ({ ...s, [k]: e.target.value }));
  const create = useMutation({
    mutationFn: () =>
      api.post("/companies", {
        name: f.name,
        website: f.website || null,
        industry: f.industry || null,
        headquarters: f.headquarters || null,
        priority: Number(f.priority),
        sources: f.board
          ? [{ kind: f.kind, board_token: f.kind === "rss" ? "" : f.board, feed_url: f.kind === "rss" ? f.board : "", region: f.region, poll_minutes: Number(f.poll) }]
          : [],
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["companies"] });
      onDone();
    },
  });
  const hint = KINDS.find((k) => k[0] === f.kind)?.[2];
  return (
    <Card title="Add company" action={<Button size="sm" variant="ghost" onClick={onDone}>Cancel</Button>}>
      <form
        className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3"
        onSubmit={(e) => {
          e.preventDefault();
          create.mutate();
        }}
      >
        <Field label="Company name"><Input required value={f.name} onChange={upd("name")} /></Field>
        <Field label="Website"><Input type="url" value={f.website} onChange={upd("website")} /></Field>
        <Field label="Priority" hint="Employer priority boosts application priority">
          <Select value={f.priority} onChange={upd("priority")}>
            <option value="0">Low</option>
            <option value="1">Normal</option>
            <option value="2">High</option>
            <option value="3">Dream employer</option>
          </Select>
        </Field>
        <Field label="Job source">
          <Select value={f.kind} onChange={upd("kind")}>
            {KINDS.map(([k, label]) => <option key={k} value={k}>{label}</option>)}
          </Select>
        </Field>
        <Field label={f.kind === "rss" ? "Feed URL" : "Board identifier"} hint={hint}>
          <Input value={f.board} onChange={upd("board")} />
        </Field>
        {f.kind === "lever" && (
          <Field label="Lever region">
            <Select value={f.region} onChange={upd("region")}>
              <option value="global">Global</option>
              <option value="eu">EU</option>
            </Select>
          </Field>
        )}
        <Field label="Poll every (minutes)"><Input type="number" min={5} max={1440} value={f.poll} onChange={upd("poll")} /></Field>
        <Field label="Industry"><Input value={f.industry} onChange={upd("industry")} /></Field>
        <Field label="Headquarters"><Input value={f.headquarters} onChange={upd("headquarters")} /></Field>
        <div className="sm:col-span-2 lg:col-span-3">
          <Button type="submit" variant="primary" busy={create.isPending}>Add to watchlist</Button>
          <InlineError error={create.error} />
        </div>
      </form>
    </Card>
  );
}

function CompanyCard({ c }: { c: Company }) {
  const qc = useQueryClient();
  const [addSource, setAddSource] = useState(false);
  const del = useMutation({
    mutationFn: () => api.del(`/companies/${c.id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["companies"] }),
  });
  return (
    <Card>
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="font-semibold">{c.name}</h3>
        {c.is_demo && <Badge tone="violet">Synthetic demo</Badge>}
        {c.priority >= 2 && <Badge tone="teal">{c.priority === 3 ? "Dream employer" : "High priority"}</Badge>}
        <span className="text-xs text-slate-500">
          {[c.industry, c.headquarters].filter(Boolean).join(" · ")}
          {c.last_successful_scan ? ` · last scan ${relativeTime(c.last_successful_scan)}` : " · not scanned yet"}
        </span>
        <div className="flex-1" />
        <Button size="sm" variant="ghost" onClick={() => setAddSource((s) => !s)}>Add source</Button>
        <Button
          size="sm"
          variant="ghost"
          onClick={() => {
            if (confirm(`Remove ${c.name} and all its jobs from the watchlist?`)) del.mutate();
          }}
        >
          Remove
        </Button>
      </div>
      {addSource && <AddSource companyId={c.id} onDone={() => setAddSource(false)} />}
      <div className="mt-2 space-y-2">
        {c.sources.filter((s) => s.kind !== "manual").map((s) => <SourceRow key={s.id} s={s} />)}
        {c.sources.filter((s) => s.kind !== "manual").length === 0 && <p className="text-sm text-slate-500">No sources yet.</p>}
      </div>
      <InlineError error={del.error} />
    </Card>
  );
}

function AddSource({ companyId, onDone }: { companyId: number; onDone: () => void }) {
  const qc = useQueryClient();
  const [kind, setKind] = useState("greenhouse");
  const [board, setBoard] = useState("");
  const add = useMutation({
    mutationFn: () =>
      api.post(`/companies/${companyId}/sources`, {
        kind,
        board_token: kind === "rss" ? "" : board,
        feed_url: kind === "rss" ? board : "",
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["companies"] });
      onDone();
    },
  });
  return (
    <form
      className="mt-3 flex flex-wrap items-end gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        add.mutate();
      }}
    >
      <Select className="w-44" value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Source type">
        {KINDS.map(([k, label]) => <option key={k} value={k}>{label}</option>)}
      </Select>
      <Input className="w-64" required placeholder={kind === "rss" ? "https://…/feed.xml" : "board identifier"} value={board} onChange={(e) => setBoard(e.target.value)} />
      <Button type="submit" busy={add.isPending}>Add</Button>
      <InlineError error={add.error} />
    </form>
  );
}

function SourceRow({ s }: { s: Source }) {
  const qc = useQueryClient();
  const [showRuns, setShowRuns] = useState(false);
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["companies"] });
    qc.invalidateQueries({ queryKey: ["runs", s.id] });
  };
  const patch = useMutation({ mutationFn: (body: Partial<Source>) => api.patch(`/sources/${s.id}`, body), onSuccess: refresh });
  const test = useMutation({ mutationFn: () => api.post<TestResult>(`/sources/${s.id}/test`) });
  const run = useMutation({
    mutationFn: () => api.post<{ status: string; error: string | null; stats: Record<string, number> | null }>(`/sources/${s.id}/run`),
    onSuccess: () => {
      refresh();
      qc.invalidateQueries({ queryKey: ["jobs"] });
    },
  });
  const del = useMutation({ mutationFn: () => api.del(`/sources/${s.id}`), onSuccess: refresh });
  const runs = useQuery({
    queryKey: ["runs", s.id],
    queryFn: () => api.get<SourceRun[]>(`/sources/${s.id}/runs?limit=10`),
    enabled: showRuns,
  });
  const [poll, setPoll] = useState(String(s.poll_minutes));

  return (
    <div className="rounded-lg border border-slate-200 p-3 text-sm dark:border-slate-800">
      <div className="flex flex-wrap items-center gap-2">
        <Badge>{s.kind}</Badge>
        <span className="font-mono text-xs">{s.board_token || s.feed_url}</span>
        <StatusBadge status={s.status} />
        {!s.baseline_completed_at && s.enabled && <Badge tone="blue" title="The first scan records existing jobs without marking them new">Baseline pending</Badge>}
        <span className="text-xs text-slate-500">
          {s.last_success_at ? `ok ${relativeTime(s.last_success_at)}` : "never succeeded"}
          {s.next_poll_at && s.enabled ? ` · next ${formatDateTime(s.next_poll_at)}` : ""}
        </span>
        <div className="flex-1" />
        <label className="flex items-center gap-1 text-xs">
          every
          <Input
            className="h-7 w-16 py-0.5 text-xs"
            type="number"
            min={5}
            max={1440}
            value={poll}
            onChange={(e) => setPoll(e.target.value)}
            onBlur={() => Number(poll) !== s.poll_minutes && patch.mutate({ poll_minutes: Number(poll) })}
            aria-label="Poll minutes"
          />
          min
        </label>
        <Button size="sm" onClick={() => patch.mutate({ enabled: !s.enabled })}>{s.enabled ? "Disable" : "Enable"}</Button>
        <Button size="sm" onClick={() => test.mutate()} busy={test.isPending}>Test</Button>
        <Button size="sm" onClick={() => run.mutate()} busy={run.isPending} disabled={!s.enabled}>Run now</Button>
        <Button size="sm" variant="ghost" onClick={() => setShowRuns((x) => !x)}>History</Button>
        <Button size="sm" variant="ghost" onClick={() => confirm("Delete this source and its jobs?") && del.mutate()}>Delete</Button>
      </div>
      {s.disabled_reason ? (
        <p className="mt-1 text-xs text-amber-700 dark:text-amber-400">{s.disabled_reason}</p>
      ) : (
        s.last_error && <p className="mt-1 text-xs text-rose-600 dark:text-rose-400">Last error: {s.last_error}</p>
      )}
      {test.data && (
        <div className="mt-2 rounded-md bg-slate-50 p-2 text-xs dark:bg-slate-800">
          {test.data.ok ? (
            <>
              <p>
                Works: {test.data.count} open jobs, {test.data.with_publication_time} with a publication time. Nothing was stored.
              </p>
              <ul className="mt-1 list-disc pl-5">
                {test.data.sample?.map((j, i) => <li key={i}>{j.title} {j.location && `· ${j.location}`}</li>)}
              </ul>
            </>
          ) : (
            <p className="text-rose-600">Test failed: {test.data.error}</p>
          )}
        </div>
      )}
      {run.data && (
        <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
          Run {run.data.status}
          {run.data.stats && `: ${run.data.stats.fetched} fetched, ${run.data.stats.new} new, ${run.data.stats.updated} updated, ${run.data.stats.closed} closed`}
          {run.data.error && ` — ${run.data.error}`}
        </p>
      )}
      {showRuns && (
        <div className="mt-2 overflow-x-auto">
          {runs.isLoading ? (
            <Loading />
          ) : runs.data?.length ? (
            <table className="w-full text-left text-xs">
              <thead className="text-slate-500">
                <tr><th className="py-1">Started</th><th>Status</th><th>Fetched</th><th>New</th><th>Updated</th><th>Closed</th><th>Reposted</th><th>Dupes</th><th>ms</th></tr>
              </thead>
              <tbody>
                {runs.data.map((r) => (
                  <tr key={r.id} className="border-t border-slate-100 dark:border-slate-800" title={r.error ?? undefined}>
                    <td className="py-1">{formatDateTime(r.started_at)}{r.is_baseline && " (baseline)"}</td>
                    <td>{r.status}</td><td>{r.fetched}</td><td>{r.new}</td><td>{r.updated}</td><td>{r.closed}</td><td>{r.reposted}</td><td>{r.duplicates}</td><td>{r.duration_ms ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="text-xs text-slate-500">No runs yet.</p>
          )}
        </div>
      )}
      <InlineError error={patch.error ?? run.error ?? del.error ?? test.error} />
    </div>
  );
}
