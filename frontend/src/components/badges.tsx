import type { Confidence, DiscoveryClass, Eligibility, EligibilityCheck, Freshness, Metric, PriorityLabel } from "../types/api";
import {
  CONFIDENCE_LABELS,
  DISCOVERY_HELP,
  DISCOVERY_LABELS,
  PRIORITY_LABELS,
  formatDateTime,
  freshnessSummary,
} from "../services/format";
import { Badge, cx } from "./ui";

export function DiscoveryBadge({ value }: { value: DiscoveryClass }) {
  const tone =
    value === "new_confirmed" ? "green" : value === "new_unconfirmed" ? "teal" : value === "reposted" ? "amber" : "slate";
  return (
    <Badge tone={tone} title={DISCOVERY_HELP[value]}>
      {DISCOVERY_LABELS[value]}
    </Badge>
  );
}

export function ConfidenceBadge({ value }: { value: Confidence }) {
  const tone = value === "high" ? "green" : value === "medium" ? "blue" : value === "low" ? "amber" : "slate";
  return <Badge tone={tone}>time {CONFIDENCE_LABELS[value]}</Badge>;
}

export function DemoBadge() {
  return (
    <Badge tone="violet" title="Synthetic data for demos and tests. Not a real vacancy.">
      Synthetic demo
    </Badge>
  );
}

export function PriorityBadge({ value }: { value: PriorityLabel }) {
  const tone = value === "apply_now" ? "green" : value === "review" ? "blue" : value === "ineligible" ? "red" : "slate";
  return <Badge tone={tone}>{PRIORITY_LABELS[value]}</Badge>;
}

export function EligibilityBadge({ value }: { value: Eligibility }) {
  const map = {
    eligible: ["green", "Eligible"],
    needs_review: ["amber", "Verify eligibility"],
    ineligible: ["red", "Ineligible"],
  } as const;
  const [tone, label] = map[value];
  return <Badge tone={tone}>{label}</Badge>;
}

export function scoreTone(score: number | null | undefined): string {
  if (score == null) return "text-slate-400";
  if (score >= 85) return "text-emerald-600 dark:text-emerald-400";
  if (score >= 70) return "text-sky-600 dark:text-sky-400";
  if (score >= 55) return "text-amber-600 dark:text-amber-400";
  return "text-slate-500";
}

export function FitScore({ score, label = "Match score", size = "md" }: { score: number | null | undefined; label?: string; size?: "md" | "lg" }) {
  return (
    <div className="text-right" aria-label={`${label}: ${score == null ? "not scored" : Math.round(score)}`}>
      <div className={cx("font-semibold tabular-nums leading-none", size === "lg" ? "text-4xl" : "text-2xl", scoreTone(score))}>
        {score == null ? "—" : `${Math.round(score)}%`}
      </div>
      <div className="mt-1 text-xs text-slate-500">{label}</div>
    </div>
  );
}

/** A stat tile. `null` renders as an em dash with the explanation; 0 renders as 0. */
export function MetricTile({ label, metric, format }: { label: string; metric: Metric | undefined; format?: (v: number) => string }) {
  const value = metric?.value;
  const display = value == null ? "—" : format ? format(value) : String(value);
  return (
    <div className="min-w-0">
      <div className="text-xs text-slate-500">{label}</div>
      <div className="mt-1 text-2xl font-semibold tabular-nums text-slate-900 dark:text-white" data-testid={`metric-${label}`}>
        {display}
      </div>
      {value == null && metric?.note && <div className="mt-0.5 text-xs text-slate-500">{metric.note}</div>}
    </div>
  );
}

export function FreshnessLine({ f, timeZone }: { f: Freshness; timeZone?: string }) {
  const title = [
    `Published: ${formatDateTime(f.published_at, timeZone)}${f.published_at_source ? ` (from ${f.published_at_source})` : ""}`,
    `Publication time confidence: ${CONFIDENCE_LABELS[f.published_confidence]}`,
    `First seen by JobRadar: ${formatDateTime(f.first_seen_at, timeZone)}`,
    f.source_updated_at ? `Source last updated: ${formatDateTime(f.source_updated_at, timeZone)}` : null,
  ]
    .filter(Boolean)
    .join("\n");
  return (
    <span title={title} className="cursor-help">
      {freshnessSummary(f)}
    </span>
  );
}

const CHECK_ICON = { pass: "✓", fail: "✕", unknown: "?" } as const;
const CHECK_TONE = {
  pass: "text-emerald-600 dark:text-emerald-400",
  fail: "text-rose-600 dark:text-rose-400",
  unknown: "text-amber-600 dark:text-amber-400",
} as const;

export function EligibilityChecks({ checks }: { checks: EligibilityCheck[] }) {
  if (!checks.length) return <p className="text-sm text-slate-500">No eligibility checks were run.</p>;
  return (
    <ul className="space-y-1.5">
      {checks.map((c, i) => (
        <li key={i} className="flex gap-2 text-sm" data-status={c.status}>
          <span aria-label={c.status} className={cx("w-4 shrink-0 text-center font-bold", CHECK_TONE[c.status])}>
            {CHECK_ICON[c.status]}
          </span>
          <span>
            <span className="font-medium">{c.check.replace(/_/g, " ")}</span>
            <span className="text-slate-500"> — {c.detail}</span>
            {c.status === "unknown" && !c.material && <span className="text-xs text-slate-400"> (informational)</span>}
          </span>
        </li>
      ))}
    </ul>
  );
}

export function Bar({ value, max = 1, tone = "bg-brand-500" }: { value: number; max?: number; tone?: string }) {
  const w = Math.max(0, Math.min(100, (value / (max || 1)) * 100));
  return (
    <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
      <div className={cx("h-full rounded-full", tone)} style={{ width: `${w}%` }} />
    </div>
  );
}
