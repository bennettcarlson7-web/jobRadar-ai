/**
 * Review queue: the ordered list of jobs you were looking at (a feed page, or the dashboard's next actions),
 * so a job page can offer "Next job" without going back. Kept per tab; empty when storage is unavailable.
 */
const KEY = "jobradar.reviewQueue";

interface Queue {
  ids: number[];
  from: string; // where the list came from, for the Back link
}

export function setReviewQueue(ids: number[], from: string): void {
  try {
    sessionStorage.setItem(KEY, JSON.stringify({ ids, from } satisfies Queue));
  } catch {
    /* storage unavailable: no next/previous */
  }
}

export function reviewNeighbours(id: number): { prev: number | null; next: number | null; position: number; total: number; from: string | null } {
  let q: Queue | null = null;
  try {
    q = JSON.parse(sessionStorage.getItem(KEY) ?? "null") as Queue | null;
  } catch {
    q = null;
  }
  const i = q?.ids.indexOf(id) ?? -1;
  if (!q || i < 0) return { prev: null, next: null, position: 0, total: 0, from: null };
  return { prev: q.ids[i - 1] ?? null, next: q.ids[i + 1] ?? null, position: i + 1, total: q.ids.length, from: q.from };
}
