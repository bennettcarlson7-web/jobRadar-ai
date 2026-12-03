import { useEffect, useMemo } from "react";
import { useSearchParams } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { api } from "../services/api";
import { relativeTime } from "../services/format";
import type { Assignment, Workspace } from "../types/team";
import { useCandidate } from "../hooks/useCandidate";
import { AssignmentPanel } from "../features/AssignmentPanel";
import { StatusBadge } from "../components/teamUi";
import { Empty, ErrorState, Loading, PageHeader, Select, cx } from "../components/ui";
import { scoreTone } from "../components/badges";

/** Bidder workspace: a keyboard-driven queue on the left, the selected opportunity on the right.
 *  The selection and the candidate filter live in the URL, so switching candidates keeps your place. */
export function WorkspacePage() {
  const [params, setParams] = useSearchParams();
  const { candidates } = useCandidate();
  const q = useQuery({ queryKey: ["workspace"], queryFn: () => api.get<Workspace>("/work/workspace"), refetchInterval: 60_000 });
  const candidate = Number(params.get("candidate")) || null;
  const selected = Number(params.get("assignment")) || null;

  const sections = useMemo(() => {
    const d = q.data;
    if (!d) return [];
    const keep = (xs: Assignment[]) => (candidate ? xs.filter((x) => x.candidate_id === candidate) : xs);
    const open = keep(d.items.filter((i) => i.status !== "completed"));
    return [
      { title: "Urgent new jobs", items: keep(d.urgent) },
      { title: "My queue", items: open },
      { title: "Available to claim", items: keep(d.available.filter((x) => !d.urgent.some((u) => u.id === x.id))) },
      { title: "Completed today", items: keep(d.items.filter((i) => i.status === "completed")) },
    ];
  }, [q.data, candidate]);
  const flat = useMemo(() => sections.flatMap((s) => s.items), [sections]);

  const select = (id: number | null) => {
    const next = new URLSearchParams(params);
    if (id) next.set("assignment", String(id));
    else next.delete("assignment");
    setParams(next, { replace: true });
  };

  useEffect(() => {
    if (!selected && flat.length) select(flat[0].id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [flat.length]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName) || e.metaKey || e.ctrlKey) return;
      if (e.key !== "j" && e.key !== "k") return;
      const i = flat.findIndex((x) => x.id === selected);
      const next = flat[Math.min(flat.length - 1, Math.max(0, i + (e.key === "j" ? 1 : -1)))];
      if (next) {
        e.preventDefault();
        select(next.id);
        document.getElementById(`ws-${next.id}`)?.scrollIntoView({ block: "nearest" });
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const d = q.data;

  return (
    <div>
      <PageHeader
        title="My workspace"
        subtitle={`${d.today.submitted} of ${d.today.target} verified submissions today · J/K to move through the queue`}
        actions={
          <label className="flex items-center gap-2 text-sm">
            <span className="text-slate-500">Candidate</span>
            <Select
              aria-label="Filter by candidate"
              value={candidate ?? ""}
              onChange={(e) => {
                const next = new URLSearchParams(params);
                if (e.target.value) next.set("candidate", e.target.value);
                else next.delete("candidate");
                setParams(next, { replace: true });
              }}
              className="w-48"
            >
              <option value="">All assigned candidates</option>
              {candidates.map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}
            </Select>
          </label>
        }
      />
      <div className="grid gap-4 lg:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
        <div className="space-y-4 lg:max-h-[calc(100vh-9rem)] lg:overflow-y-auto" data-testid="workspace-queue">
          {flat.length === 0 && (
            <Empty title="Nothing in your queue">New opportunities for your candidates appear here when they are found.</Empty>
          )}
          {sections.map((s) => s.items.length > 0 && (
            <section key={s.title}>
              <h2 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500">{s.title} ({s.items.length})</h2>
              <ul className="space-y-1.5">
                {s.items.map((a) => (
                  <li key={`${s.title}-${a.id}`}>
                    <button
                      id={`ws-${a.id}`}
                      onClick={() => select(a.id)}
                      className={cx(
                        "focus-ring w-full rounded-lg border p-2.5 text-left text-sm",
                        a.id === selected
                          ? "border-brand-500 bg-brand-50 dark:bg-brand-700/20"
                          : "border-slate-200 bg-white hover:border-slate-300 dark:border-slate-800 dark:bg-slate-900",
                      )}
                      data-testid="ws-item"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <span className="font-medium text-slate-900 dark:text-white">{a.title}</span>
                        <span className={cx("text-sm font-semibold", scoreTone(a.fit_score))}>{a.fit_score == null ? "—" : Math.round(a.fit_score)}</span>
                      </div>
                      <div className="text-xs text-slate-500">{a.company} · {a.candidate?.label}</div>
                      <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-slate-500">
                        <StatusBadge status={a.status} kind="assignment" />
                        {a.priority_label && <span>{a.priority_label.replace("_", " ")}</span>}
                        <span>· {a.published_at ? `published ${relativeTime(a.published_at)}` : `seen ${relativeTime(a.first_seen_at)}`}</span>
                      </div>
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
        <div className="min-w-0">
          {selected ? <AssignmentPanel id={selected} /> : <Empty title="Select an opportunity" />}
        </div>
      </div>
    </div>
  );
}
