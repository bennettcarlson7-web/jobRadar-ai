import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";
import type { FeedEvent, Live } from "../types/tracking";

/**
 * Live tracking updates without a page refresh. Polls GET /api/tracking/live with an event-id cursor (works on
 * serverless hosting where long-lived connections are not available). Polls only while the tab is visible;
 * when new events arrive, the given query keys are invalidated so lists and KPIs refresh in place.
 */
export function useLive(opts: { candidateId?: number | null; intervalMs?: number; invalidate?: unknown[][] } = {}) {
  const { candidateId = null, intervalMs = 15000, invalidate = [] } = opts;
  const qc = useQueryClient();
  const cursor = useRef<number | null>(null);
  const [events, setEvents] = useState<FeedEvent[]>([]);
  const [live, setLive] = useState<Live | null>(null);
  const [fresh, setFresh] = useState<Set<number>>(new Set());
  const keys = JSON.stringify(invalidate);

  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    cursor.current = null;
    setEvents([]);
    const tick = async () => {
      if (stopped) return;
      if (document.visibilityState === "visible") {
        try {
          const since = cursor.current ?? 0;
          const q = new URLSearchParams({ since: String(since) });
          if (candidateId) q.set("candidate_id", String(candidateId));
          const r = await api.get<Live>(`/tracking/live?${q}`);
          if (stopped) return;
          setLive(r);
          if (cursor.current === null) {
            setEvents(r.events.slice(0, 40));
          } else if (r.events.length) {
            setEvents((prev) => [...r.events, ...prev].slice(0, 60));
            setFresh(new Set(r.events.map((e) => e.id)));
            for (const k of JSON.parse(keys) as unknown[][]) qc.invalidateQueries({ queryKey: k });
          }
          cursor.current = r.cursor;
        } catch {
          // transient: try again next tick
        }
      }
      timer = setTimeout(tick, intervalMs);
    };
    void tick();
    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
    };
  }, [candidateId, intervalMs, keys, qc]);

  return { events, live, fresh };
}
