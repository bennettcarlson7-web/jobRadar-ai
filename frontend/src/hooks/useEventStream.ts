import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";

export interface StreamToast {
  id: number;
  text: string;
}

type StreamState = "connecting" | "live" | "offline";

interface FeedEventMsg {
  id: number;
  type: string;
  payload?: Record<string, unknown> & { count?: number; company?: string; title?: string };
}

interface EventsPoll {
  transport: "sse" | "poll";
  cursor: number;
  events: FeedEventMsg[];
}

const POLL_MS = 20_000;
const EVENT_TYPES = ["jobs.new", "matches.updated", "alert.new", "source.failed"] as const;

/** Keeps queries fresh as feed events arrive. Self-hosted servers push them over Server-Sent Events
 * (/api/stream); serverless hosts such as Vercel cannot hold a stream open, so there the hook polls
 * /api/events, skipping requests while the tab is hidden. The server says which transport to use. */
export function useEventStream(enabled: boolean) {
  const qc = useQueryClient();
  const [state, setState] = useState<StreamState>("connecting");
  const [toasts, setToasts] = useState<StreamToast[]>([]);
  const retry = useRef(0);

  useEffect(() => {
    if (!enabled) return;
    let es: EventSource | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let closed = false;
    let cursor = 0;

    const push = (text: string) => {
      const id = Date.now() + Math.random();
      setToasts((t) => [...t.slice(-2), { id, text }]);
      setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 6000);
    };

    const handle = (data: FeedEventMsg) => {
      switch (data.type) {
        case "jobs.new": {
          const n = data.payload?.count ?? 1;
          push(`${n} new job${n === 1 ? "" : "s"} at ${data.payload?.company ?? "a watched employer"}`);
          qc.invalidateQueries({ queryKey: ["jobs"] });
          qc.invalidateQueries({ queryKey: ["dashboard"] });
          break;
        }
        case "matches.updated":
          qc.invalidateQueries({ queryKey: ["jobs"] });
          qc.invalidateQueries({ queryKey: ["dashboard"] });
          qc.invalidateQueries({ queryKey: ["job"] });
          break;
        case "alert.new":
          push(`High-priority match: ${data.payload?.title ?? "new job"}`);
          qc.invalidateQueries({ queryKey: ["alerts"] });
          break;
        case "source.failed":
          qc.invalidateQueries({ queryKey: ["health"] });
          break;
      }
    };

    const connectSse = () => {
      es = new EventSource(`/api/stream?since=${cursor}`);
      es.addEventListener("ready", () => {
        retry.current = 0;
        setState("live");
      });
      for (const type of EVENT_TYPES) {
        es.addEventListener(type, (ev) => {
          const data = JSON.parse((ev as MessageEvent).data) as FeedEventMsg;
          cursor = Math.max(cursor, data.id);
          handle(data);
        });
      }
      es.onerror = () => {
        setState("offline");
        if (es && es.readyState === EventSource.CLOSED && !closed) {
          es.close();
          const delay = Math.min(30000, 1000 * 2 ** retry.current++);
          timer = setTimeout(connectSse, delay);
        }
      };
    };

    const poll = async () => {
      if (closed) return;
      if (document.visibilityState === "visible") {
        try {
          const res = await api.get<EventsPoll>(`/events?since=${cursor}`);
          cursor = res.cursor;
          res.events.forEach(handle);
          setState("live");
        } catch {
          setState("offline");
        }
      }
      if (!closed) timer = setTimeout(poll, POLL_MS);
    };

    const start = async () => {
      try {
        const first = await api.get<EventsPoll>("/events");
        if (closed) return;
        cursor = first.cursor;
        retry.current = 0;
        if (first.transport === "sse" && typeof EventSource !== "undefined") {
          connectSse();
        } else {
          setState("live");
          timer = setTimeout(poll, POLL_MS);
        }
      } catch {
        setState("offline");
        if (!closed) timer = setTimeout(start, Math.min(30000, 1000 * 2 ** retry.current++));
      }
    };
    void start();

    return () => {
      closed = true;
      if (timer) clearTimeout(timer);
      es?.close();
    };
  }, [enabled, qc]);

  return { state, toasts };
}
