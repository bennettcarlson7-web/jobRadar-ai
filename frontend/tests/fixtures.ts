import type { FeedItem, Freshness } from "../src/types/api";

export const NOW = new Date("2026-11-28T12:00:00Z");

export function freshness(p: Partial<Freshness> = {}): Freshness {
  return {
    discovery_class: "new_confirmed",
    published_at: "2026-11-28T11:00:00Z",
    published_at_source: "greenhouse.first_published",
    published_confidence: "high",
    last_published_at: null,
    source_updated_at: null,
    first_seen_at: "2026-11-28T11:05:00Z",
    last_seen_at: "2026-11-28T11:55:00Z",
    last_verified_at: "2026-11-28T11:55:00Z",
    closed_at: null,
    update_count: 0,
    ...p,
  };
}

export function feedItem(p: Partial<FeedItem> = {}): FeedItem {
  return {
    id: 7,
    title: "Senior AI Platform Engineer",
    company: { id: 1, name: "Northwind Analytics (Demo)", priority: 3 },
    source_kind: "demo",
    location: "Remote - United States",
    workplace_type: "remote",
    employment_type: "full_time",
    department: null,
    apply_url: "https://example.com/demo-jobs/7",
    status: "open",
    is_demo: true,
    salary: { min: 190000, max: 230000, currency: "USD", interval: "year", text: null },
    freshness: freshness(),
    duplicate: { canonical_id: null, reposted_from_id: null, possible_duplicate_of_id: null, reason: null },
    skills: ["Python", "AWS"],
    match: {
      fit_score: 85.2,
      priority_score: 91.9,
      priority_label: "apply_now",
      eligibility: "eligible",
      matching_skills: ["Python", "AWS", "RAG"],
      missing_required: [],
      bookmarked: false,
      stage: "scored",
    },
    ...p,
  };
}
