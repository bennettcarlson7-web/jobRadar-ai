import { useState } from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";
import type { FeedItem, FeedResponse, Health, SavedSearch } from "../types/api";
import { useCandidate } from "../hooks/useCandidate";
import {
  DEFAULT_FILTERS,
  PAGE_SIZE,
  activeFilterCount,
  buildFeedQuery,
  normalizeFilters,
  type FeedFilters,
  type SortKey,
} from "../features/feedFilters";
import { Button, Card, Empty, ErrorState, Field, InlineError, Input, Loading, Notice, PageHeader, Select, cx } from "../components/ui";
import { JobCard } from "../components/JobCard";
import { Link } from "react-router";
import { ImportJobDialog } from "../features/ImportJob";

const FRESHNESS = [1, 3, 6, 12, 24];
const PRIORITIES = [
  ["apply_now", "Apply now"],
  ["review", "Review"],
  ["consider", "Consider"],
  ["low", "Low"],
] as const;
const WORKPLACES = [
  ["remote", "Remote"],
  ["hybrid", "Hybrid"],
  ["onsite", "On-site"],
] as const;

function toggle(list: string[], v: string): string[] {
  return list.includes(v) ? list.filter((x) => x !== v) : [...list, v];
}

function Chip({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className={cx(
        "focus-ring rounded-full border px-2.5 py-0.5 text-xs font-medium",
        active
          ? "border-brand-600 bg-brand-600 text-white"
          : "border-slate-300 text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800",
      )}
    >
      {children}
    </button>
  );
}

export function FeedPage() {
  const qc = useQueryClient();
  const { candidateId, candidate, isLoading } = useCandidate();
  const [filters, setFilters] = useState<FeedFilters>(DEFAULT_FILTERS);
  const [page, setPage] = useState(0);
  const [showMore, setShowMore] = useState(false);
  const [searchName, setSearchName] = useState("");
  const [importOpen, setImportOpen] = useState(false);
  const set = (patch: Partial<FeedFilters>) => {
    setFilters((f) => ({ ...f, ...patch }));
    setPage(0);
  };

  // Without a profile there is nothing to score against: show the newest jobs instead.
  const hasProfile = candidateId != null;
  const sort: SortKey = !hasProfile && (filters.sort === "priority" || filters.sort === "fit") ? "published" : filters.sort;
  const path = `/jobs${buildFeedQuery({ ...filters, sort }, candidateId, page)}`;
  const feed = useQuery({
    queryKey: ["jobs", candidateId, path],
    queryFn: () => api.get<FeedResponse>(path),
    enabled: !isLoading,
    placeholderData: keepPreviousData,
  });
  const health = useQuery({ queryKey: ["health"], queryFn: () => api.get<Health>("/system/health") });
  const remoteUsOnly = health.data?.mode.job_scope === "remote_us";
  const saved = useQuery({
    queryKey: ["saved-searches", candidateId],
    queryFn: () => api.get<SavedSearch[]>(`/candidates/${candidateId}/saved-searches`),
    enabled: candidateId != null,
  });
  const save = useMutation({
    mutationFn: () => api.post(`/candidates/${candidateId}/saved-searches`, { name: searchName.trim(), filters }),
    onSuccess: () => {
      setSearchName("");
      qc.invalidateQueries({ queryKey: ["saved-searches"] });
    },
  });
  const removeSaved = useMutation({
    mutationFn: (id: number) => api.del(`/candidates/${candidateId}/saved-searches/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["saved-searches"] }),
  });
  const bookmark = useMutation({
    mutationFn: (job: FeedItem) =>
      api.post(`/jobs/${job.id}/bookmark`, { candidate_id: candidateId, value: !job.match?.bookmarked }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["jobs"] }),
  });

  if (isLoading) return <Loading />;

  const total = feed.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const nActive = activeFilterCount(filters);

  return (
    <div className="space-y-4">
      <PageHeader
        title="Live job feed"
        subtitle={remoteUsOnly
          ? "Remote jobs open to the US. Updates automatically as watched employers publish new roles."
          : "Updates automatically as watched employers publish new roles."}
        actions={<Button onClick={() => setImportOpen(true)}>Import a job</Button>}
      />
      {importOpen && <ImportJobDialog onClose={() => setImportOpen(false)} />}
      {!hasProfile && (
        <Notice>
          Showing the newest {remoteUsOnly ? "remote, US-open " : ""}jobs from every watched employer.{" "}
          <Link to="/candidates" className="font-medium underline">
            Create a profile
          </Link>{" "}
          to see which ones fit you, whether you're eligible, and to get alerts.
        </Notice>
      )}

      <Card>
        <div className="flex flex-wrap items-end gap-3">
          <Field label="Search" className="min-w-48 flex-1">
            <Input
              type="search"
              placeholder="Skill, job title or company"
              value={filters.q}
              onChange={(e) => set({ q: e.target.value })}
            />
          </Field>
          <Field label="Sort by" className="w-44">
            <Select value={sort} onChange={(e) => set({ sort: e.target.value as SortKey })}>
              {hasProfile && <option value="priority">Application priority</option>}
              {hasProfile && <option value="fit">Fit score</option>}
              <option value="published">Publication date</option>
              <option value="discovered">Discovery date</option>
            </Select>
          </Field>
        </div>

        <div className="mt-3 flex flex-wrap items-center gap-2">
          <span className="text-xs font-medium text-slate-500">Posted within</span>
          <Chip active={filters.freshnessHours == null} onClick={() => set({ freshnessHours: null })}>
            Any time
          </Chip>
          {FRESHNESS.map((h) => (
            <Chip key={h} active={filters.freshnessHours === h} onClick={() => set({ freshnessHours: h })}>
              {h}h
            </Chip>
          ))}
          <label className="ml-1 flex items-center gap-1.5 text-xs text-slate-600 dark:text-slate-400">
            <input
              type="checkbox"
              checked={filters.confirmedOnly}
              disabled={filters.freshnessHours == null}
              onChange={(e) => set({ confirmedOnly: e.target.checked })}
            />
            Confirmed publication time only
          </label>
        </div>

        <div className="mt-2 flex flex-wrap items-center gap-2">
          {hasProfile && (
            <>
              <span className="text-xs font-medium text-slate-500">Priority</span>
              {PRIORITIES.map(([v, label]) => (
                <Chip key={v} active={filters.priority.includes(v)} onClick={() => set({ priority: toggle(filters.priority, v) })}>
                  {label}
                </Chip>
              ))}
            </>
          )}
          {!remoteUsOnly && (
            <>
              <span className={cx("text-xs font-medium text-slate-500", hasProfile && "ml-2")}>Work</span>
              {WORKPLACES.map(([v, label]) => (
                <Chip key={v} active={filters.workplace.includes(v)} onClick={() => set({ workplace: toggle(filters.workplace, v) })}>
                  {label}
                </Chip>
              ))}
            </>
          )}
          {hasProfile && (
            <Chip active={filters.bookmarked} onClick={() => set({ bookmarked: !filters.bookmarked })}>
              ★ Bookmarked
            </Chip>
          )}
          <button type="button" className="ml-auto text-xs text-brand-600 hover:underline" onClick={() => setShowMore((s) => !s)}>
            {showMore ? "Fewer filters" : "More filters"}
          </button>
        </div>

        {showMore && (
          <div className="mt-3 grid gap-3 border-t border-slate-200 pt-3 sm:grid-cols-2 lg:grid-cols-4 dark:border-slate-800">
            {hasProfile && (
              <Field label="Minimum fit score">
                <Input
                  type="number"
                  min={0}
                  max={100}
                  value={filters.minFit ?? ""}
                  onChange={(e) => set({ minFit: e.target.value === "" ? null : Number(e.target.value) })}
                />
              </Field>
            )}
            <Field label="Location contains">
              <Input value={filters.location} placeholder="e.g. Europe, Canada" onChange={(e) => set({ location: e.target.value })} />
            </Field>
            <Field label="Minimum yearly salary" hint="Jobs without a published salary stay visible.">
              <Input
                type="number"
                min={0}
                step={5000}
                value={filters.salaryMin ?? ""}
                onChange={(e) => set({ salaryMin: e.target.value === "" ? null : Number(e.target.value) })}
              />
            </Field>
            {hasProfile && (
              <label className="flex items-center gap-2 self-end pb-2 text-sm">
                <input
                  type="checkbox"
                  checked={filters.includeIneligible}
                  onChange={(e) => set({ includeIneligible: e.target.checked })}
                />
                Show ineligible jobs
              </label>
            )}
          </div>
        )}

        <div className={cx("mt-3 flex flex-wrap items-center gap-2 border-t border-slate-200 pt-3 dark:border-slate-800", !hasProfile && nActive === 0 && "hidden")}>
          {hasProfile && <span className="text-xs font-medium text-slate-500">Saved searches</span>}
          {!hasProfile ? null : saved.data?.length ? (
            saved.data.map((s) => (
              <span key={s.id} className="inline-flex items-center rounded-full border border-slate-300 dark:border-slate-700">
                <button
                  type="button"
                  className="px-2.5 py-0.5 text-xs hover:text-brand-600"
                  onClick={() => {
                    setFilters(normalizeFilters(s.filters));
                    setPage(0);
                  }}
                >
                  {s.name}
                </button>
                <button
                  type="button"
                  aria-label={`Delete saved search ${s.name}`}
                  className="pr-2 text-xs text-slate-400 hover:text-rose-600"
                  onClick={() => removeSaved.mutate(s.id)}
                >
                  ×
                </button>
              </span>
            ))
          ) : (
            <span className="text-xs text-slate-400">none yet</span>
          )}
          <form
            className="ml-auto flex items-center gap-1.5"
            onSubmit={(e) => {
              e.preventDefault();
              if (searchName.trim()) save.mutate();
            }}
          >
            {hasProfile && (
              <>
                <Input className="h-7 w-40 py-0.5 text-xs" placeholder="Name this search" value={searchName} onChange={(e) => setSearchName(e.target.value)} />
                <Button size="sm" type="submit" disabled={!searchName.trim()} busy={save.isPending}>
                  Save
                </Button>
              </>
            )}
            {nActive > 0 && (
              <Button size="sm" variant="ghost" onClick={() => set(DEFAULT_FILTERS)}>
                Clear ({nActive})
              </Button>
            )}
          </form>
        </div>
        <InlineError error={save.error ?? bookmark.error} />
      </Card>

      <div className="flex items-center justify-between text-sm text-slate-500">
        <span aria-live="polite">
          {feed.data ? `${total} job${total === 1 ? "" : "s"}` : ""}
          {feed.isFetching && !feed.isLoading ? " · refreshing…" : ""}
        </span>
        {feed.data && feed.data.pending_analysis > 0 && <span>{feed.data.pending_analysis} jobs still being analyzed</span>}
      </div>

      {feed.isLoading ? (
        <Loading label="Loading jobs…" />
      ) : feed.error ? (
        <ErrorState error={feed.error} onRetry={() => feed.refetch()} />
      ) : feed.data && feed.data.items.length ? (
        <div className="space-y-3">
          {feed.data.items.map((j) => (
            <JobCard key={j.id} job={j} timeZone={candidate?.timezone} onBookmark={hasProfile ? (job) => bookmark.mutate(job) : undefined} showScore={hasProfile} />
          ))}
        </div>
      ) : (
        <Empty title={nActive ? "No jobs match these filters" : "No jobs yet"}>
          {nActive
            ? "Try a wider freshness window or fewer filters."
            : "Watched employers' open roles appear here after their first check. That happens automatically, or use Check all now on the Employer watchlist."}
        </Empty>
      )}

      {pages > 1 && (
        <div className="flex items-center justify-center gap-3 text-sm">
          <Button size="sm" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>
            ← Previous
          </Button>
          <span className="tabular-nums text-slate-500">
            Page {page + 1} of {pages}
          </span>
          <Button size="sm" disabled={page + 1 >= pages} onClick={() => setPage((p) => p + 1)}>
            Next →
          </Button>
        </div>
      )}
    </div>
  );
}
