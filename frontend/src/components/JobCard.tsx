import { Link } from "react-router";
import type { FeedItem } from "../types/api";
import { formatSalary, placeLine } from "../services/format";
import { Badge } from "./ui";
import { DemoBadge, DiscoveryBadge, EligibilityBadge, FitScore, FreshnessLine, PriorityBadge } from "./badges";

export function JobCard({ job, timeZone, onBookmark, showScore = true, isNew = false, onCompany }: {
  job: FeedItem;
  timeZone?: string;
  onBookmark?: (job: FeedItem) => void;
  /** Off when there is no profile to score against, so an empty score isn't shown. */
  showScore?: boolean;
  /** Found since the previous visit. */
  isNew?: boolean;
  /** Clicking the company name shows only that employer's jobs. */
  onCompany?: (name: string) => void;
}) {
  const m = job.match;
  const salary = formatSalary(job.salary);
  const skills = m?.matching_skills.length ? m.matching_skills : job.skills;
  return (
    <article
      data-testid="job-card"
      className="flex gap-4 rounded-xl border border-slate-200 bg-white p-4 transition-shadow hover:shadow-md dark:border-slate-800 dark:bg-slate-900"
    >
      <div className="min-w-0 flex-1">
        <div className="flex items-start gap-2">
          <Link
            to={`/jobs/${job.id}`}
            className="focus-ring truncate font-semibold text-slate-900 hover:text-brand-700 dark:text-white dark:hover:text-brand-500"
          >
            {job.title}
          </Link>
          {isNew && <Badge tone="green" title="Found since your last visit">New</Badge>}
        </div>
        <p className="mt-0.5 text-sm text-slate-600 dark:text-slate-400">
          {onCompany ? (
            <button
              type="button"
              title={`Show only ${job.company.name} jobs`}
              className="focus-ring hover:text-brand-600 hover:underline"
              onClick={() => onCompany(job.company.name)}
            >
              {job.company.name}
            </button>
          ) : (
            job.company.name
          )}{" "}
          · {placeLine(job.workplace_type, job.location)}
        </p>
        <p className="mt-0.5 text-xs text-slate-500">
          <FreshnessLine f={job.freshness} timeZone={timeZone} />
          {salary ? ` · ${salary}` : ""}
        </p>
        {skills.length > 0 && <p className="mt-1.5 text-sm text-slate-700 dark:text-slate-300">{skills.slice(0, 5).join(" · ")}</p>}
        <div className="mt-2 flex flex-wrap gap-1.5">
          {m && m.priority_label !== "low" && <PriorityBadge value={m.priority_label} />}
          {job.role_track === "management" && <Badge tone="violet">Management</Badge>}
          {showScore && m?.confidence_label === "low" && (
            <Badge tone="slate" title="Little evidence behind this score: see the job for why">Low confidence</Badge>
          )}
          {/* One "New" per card: the tag by the title already says it. */}
          {job.freshness.discovery_class !== "baseline" && !(isNew && job.freshness.discovery_class.startsWith("new_")) && (
            <DiscoveryBadge value={job.freshness.discovery_class} />
          )}
          {m && m.eligibility !== "eligible" && <EligibilityBadge value={m.eligibility} />}
          {job.is_demo && <DemoBadge />}
          {job.status === "closed" && <Badge tone="red">Closed</Badge>}
          {m?.missing_required.length ? <Badge tone="amber">Missing {m.missing_required.slice(0, 2).join(", ")}</Badge> : null}
        </div>
      </div>
      <div className="flex shrink-0 flex-col items-end justify-between gap-2">
        {showScore ? <FitScore score={m?.fit_score} /> : <span />}
        <div className="flex items-center gap-1">
          {onBookmark && m && (
            <button
              type="button"
              aria-label={m.bookmarked ? "Remove bookmark" : "Bookmark"}
              aria-pressed={m.bookmarked}
              onClick={() => onBookmark(job)}
              className="focus-ring rounded-md px-1.5 py-1 text-lg leading-none text-slate-400 hover:text-amber-500"
            >
              {m.bookmarked ? "★" : "☆"}
            </button>
          )}
          {job.apply_url && (
            <a
              href={job.apply_url}
              target="_blank"
              rel="noopener noreferrer"
              className="focus-ring rounded-md border border-slate-300 px-2 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
            >
              Apply ↗
            </a>
          )}
        </div>
      </div>
    </article>
  );
}
