import { qs } from "../services/api";

export type SortKey = "priority" | "fit" | "published" | "discovered";

export interface FeedFilters {
  q: string;
  freshnessHours: number | null;
  confirmedOnly: boolean;
  minFit: number | null;
  priority: string[];
  workplace: string[];
  location: string;
  salaryMin: number | null;
  bookmarked: boolean;
  includeIneligible: boolean;
  /** Only jobs found since the previous visit. */
  newOnly: boolean;
  /** Also show roles on the other track (e.g. management roles for an IC profile). */
  otherTracks: boolean;
  sort: SortKey;
}

export const DEFAULT_FILTERS: FeedFilters = {
  q: "",
  freshnessHours: null,
  confirmedOnly: false,
  minFit: null,
  priority: [],
  workplace: [],
  location: "",
  salaryMin: null,
  bookmarked: false,
  includeIneligible: false,
  newOnly: false,
  otherTracks: false,
  sort: "priority",
};

export const PAGE_SIZE = 25;

/** Map UI filters to the backend's GET /api/jobs query parameters. */
export function buildFeedQuery(
  f: FeedFilters,
  candidateId: number | null,
  page = 0,
  pageSize = PAGE_SIZE,
  lastVisit: string | null = null,
): string {
  return qs({
    candidate_id: candidateId ?? undefined,
    q: f.q.trim() || undefined,
    freshness_hours: f.freshnessHours ?? undefined,
    confirmed_only: f.freshnessHours != null && f.confirmedOnly ? true : undefined,
    min_fit: f.minFit ?? undefined,
    priority: f.priority.length ? f.priority : undefined,
    workplace: f.workplace.length ? f.workplace : undefined,
    location: f.location.trim() || undefined,
    salary_min: f.salaryMin ?? undefined,
    bookmarked: f.bookmarked || undefined,
    include_ineligible: f.includeIneligible || undefined,
    since: lastVisit && f.newOnly ? lastVisit : undefined,
    include_other_tracks: f.otherTracks || undefined,
    count_new_since: lastVisit ?? undefined,
    sort: f.sort,
    limit: pageSize,
    offset: page * pageSize,
  });
}

export function activeFilterCount(f: FeedFilters): number {
  let n = 0;
  if (f.q.trim()) n++;
  if (f.freshnessHours != null) n++;
  if (f.minFit != null) n++;
  if (f.priority.length) n++;
  if (f.workplace.length) n++;
  if (f.location.trim()) n++;
  if (f.salaryMin != null) n++;
  if (f.bookmarked) n++;
  if (f.includeIneligible) n++;
  if (f.newOnly) n++;
  if (f.otherTracks) n++;
  return n;
}

export function normalizeFilters(raw: Record<string, unknown>): FeedFilters {
  return { ...DEFAULT_FILTERS, ...(raw as Partial<FeedFilters>) };
}

// The feed keeps its filters and page in the address, so going back from a job (or reloading, or sharing the
// link) returns to exactly the same list. Only values that differ from the defaults are written.
const LIST_KEYS = { priority: "priority", workplace: "work" } as const;

export function filtersToParams(f: FeedFilters, page = 0): URLSearchParams {
  const p = new URLSearchParams();
  if (f.q.trim()) p.set("q", f.q);
  if (f.freshnessHours != null) p.set("posted", String(f.freshnessHours));
  if (f.confirmedOnly) p.set("confirmed", "1");
  if (f.minFit != null) p.set("minfit", String(f.minFit));
  for (const [field, key] of Object.entries(LIST_KEYS)) {
    const list = f[field as keyof typeof LIST_KEYS];
    if (list.length) p.set(key, list.join(","));
  }
  if (f.location.trim()) p.set("loc", f.location);
  if (f.salaryMin != null) p.set("salary", String(f.salaryMin));
  if (f.bookmarked) p.set("starred", "1");
  if (f.includeIneligible) p.set("inelig", "1");
  if (f.newOnly) p.set("new", "1");
  if (f.otherTracks) p.set("tracks", "all");
  if (f.sort !== DEFAULT_FILTERS.sort) p.set("sort", f.sort);
  if (page > 0) p.set("page", String(page + 1));
  return p;
}

const SORTS: SortKey[] = ["priority", "fit", "published", "discovered"];

function num(v: string | null): number | null {
  if (v == null || v === "") return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

export function filtersFromParams(p: URLSearchParams): { filters: FeedFilters; page: number } {
  const list = (key: string) => (p.get(key) ?? "").split(",").filter(Boolean);
  const sort = p.get("sort") as SortKey | null;
  const filters: FeedFilters = {
    q: p.get("q") ?? "",
    freshnessHours: num(p.get("posted")),
    confirmedOnly: p.get("confirmed") === "1",
    minFit: num(p.get("minfit")),
    priority: list(LIST_KEYS.priority),
    workplace: list(LIST_KEYS.workplace),
    location: p.get("loc") ?? "",
    salaryMin: num(p.get("salary")),
    bookmarked: p.get("starred") === "1",
    includeIneligible: p.get("inelig") === "1",
    newOnly: p.get("new") === "1",
    otherTracks: p.get("tracks") === "all",
    sort: sort && SORTS.includes(sort) ? sort : DEFAULT_FILTERS.sort,
  };
  const page = Math.max(0, Math.floor(num(p.get("page")) ?? 1) - 1);
  return { filters, page };
}
