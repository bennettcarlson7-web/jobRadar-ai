/**
 * "New since your last visit": when this browser last opened JobRadar.
 *
 * The time is read once per tab, so the same jobs stay marked as new while you browse; after a long pause
 * (or in a new tab) it moves forward to the previous visit. Storage can be unavailable (private windows,
 * blocked site data); then nothing is marked as new.
 */
const VISIT_KEY = "jobradar.lastVisit";
const TAB_KEY = "jobradar.since";
const ROLL_AFTER_MS = 6 * 60 * 60 * 1000;

let cached: string | null | undefined;

export function lastVisit(now: Date = new Date()): string | null {
  if (cached !== undefined) return cached;
  let since: string | null = null;
  try {
    const tab = JSON.parse(sessionStorage.getItem(TAB_KEY) ?? "null") as { since: string | null; at: number } | null;
    if (tab && now.getTime() - tab.at < ROLL_AFTER_MS) {
      since = tab.since;
    } else {
      since = localStorage.getItem(VISIT_KEY);
      sessionStorage.setItem(TAB_KEY, JSON.stringify({ since, at: now.getTime() }));
    }
    localStorage.setItem(VISIT_KEY, now.toISOString());
  } catch {
    since = null;
  }
  cached = since && !Number.isNaN(Date.parse(since)) ? since : null;
  return cached;
}

export function isNewSince(firstSeenAt: string, since: string | null): boolean {
  return since != null && Date.parse(firstSeenAt) > Date.parse(since);
}

/** For tests. */
export function resetLastVisit(): void {
  cached = undefined;
}
