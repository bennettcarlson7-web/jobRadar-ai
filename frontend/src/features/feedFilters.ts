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
  sort: "priority",
};

export const PAGE_SIZE = 25;

/** Map UI filters to the backend's GET /api/jobs query parameters. */
export function buildFeedQuery(f: FeedFilters, candidateId: number | null, page = 0, pageSize = PAGE_SIZE): string {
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
  return n;
}

export function normalizeFilters(raw: Record<string, unknown>): FeedFilters {
  return { ...DEFAULT_FILTERS, ...(raw as Partial<FeedFilters>) };
}
