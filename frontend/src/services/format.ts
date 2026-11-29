import type { Confidence, DiscoveryClass, Freshness, PriorityLabel, Salary } from "../types/api";

export function relativeTime(iso: string | null | undefined, now: Date = new Date()): string {
  if (!iso) return "unknown";
  const diff = (now.getTime() - new Date(iso).getTime()) / 1000;
  if (diff < 0) return "just now";
  if (diff < 60) return "just now";
  const m = Math.floor(diff / 60);
  if (m < 60) return `${m} min ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h} hour${h === 1 ? "" : "s"} ago`;
  const d = Math.floor(h / 24);
  if (d < 30) return `${d} day${d === 1 ? "" : "s"} ago`;
  const mo = Math.floor(d / 30);
  return `${mo} month${mo === 1 ? "" : "s"} ago`;
}

export function formatDateTime(iso: string | null | undefined, timeZone?: string): string {
  if (!iso) return "—";
  try {
    return new Intl.DateTimeFormat(undefined, {
      dateStyle: "medium",
      timeStyle: "short",
      timeZone: timeZone || undefined,
    }).format(new Date(iso));
  } catch {
    return new Date(iso).toLocaleString();
  }
}

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium" }).format(new Date(iso));
}

export const DISCOVERY_LABELS: Record<DiscoveryClass, string> = {
  new_confirmed: "New",
  new_unconfirmed: "New (unconfirmed time)",
  discovered_late: "Discovered late",
  reposted: "Reposted",
  baseline: "Existing",
  manual: "Imported",
};

export const DISCOVERY_HELP: Record<DiscoveryClass, string> = {
  new_confirmed: "Published after the previous scan; confirmed by the source's publication timestamp.",
  new_unconfirmed: "First seen after monitoring began, but the source gives no publication time.",
  discovered_late: "First seen now, but the source says it was published earlier.",
  reposted: "Matches a vacancy this employer listed before; not a genuinely new opening.",
  baseline: "Already listed when monitoring of this source began.",
  manual: "Imported by hand.",
};

export const CONFIDENCE_LABELS: Record<Confidence, string> = {
  high: "confirmed",
  medium: "likely",
  low: "unreliable",
  none: "not provided",
};

/** One-line freshness summary: what time we can trust, and how much. */
export function freshnessSummary(f: Freshness, now: Date = new Date()): string {
  if (f.published_at && (f.published_confidence === "high" || f.published_confidence === "medium")) {
    return `Posted ${relativeTime(f.published_at, now)} (${CONFIDENCE_LABELS[f.published_confidence]})`;
  }
  return `First seen ${relativeTime(f.first_seen_at, now)} · publication time ${CONFIDENCE_LABELS[f.published_confidence]}`;
}

export const PRIORITY_LABELS: Record<PriorityLabel, string> = {
  apply_now: "Apply now",
  review: "Review and apply",
  consider: "Consider",
  low: "Low priority",
  ineligible: "Ineligible",
};

export const WORKPLACE_LABELS: Record<string, string> = {
  remote: "Remote",
  hybrid: "Hybrid",
  onsite: "On-site",
  unknown: "Arrangement not stated",
};

export function formatSalary(s: Salary): string | null {
  if (s.min == null && s.max == null) return s.text || null;
  const cur = s.currency || "";
  const fmt = (n: number) =>
    n >= 1000 ? `${Math.round(n / 1000)}k` : n.toLocaleString(undefined, { maximumFractionDigits: 0 });
  const range = s.min != null && s.max != null && s.min !== s.max ? `${fmt(s.min)}–${fmt(s.max)}` : fmt((s.max ?? s.min)!);
  const per = s.interval ? ` / ${s.interval}` : "";
  return `${cur} ${range}${per}`.trim();
}

export function pct(v: number | null | undefined, digits = 0): string {
  if (v == null) return "—";
  return `${(v * 100).toFixed(digits)}%`;
}

export function humanize(s: string): string {
  return s.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

/** "Remote · Remote - US" reads badly: drop the arrangement when the location already states it. */
export function placeLine(workplace: string, location: string): string {
  const label = WORKPLACE_LABELS[workplace] ?? workplace;
  if (!location) return label;
  const loc = location.toLowerCase();
  if (loc.includes(workplace) || (workplace === "onsite" && loc.includes("on-site"))) return location;
  return `${label} · ${location}`;
}
