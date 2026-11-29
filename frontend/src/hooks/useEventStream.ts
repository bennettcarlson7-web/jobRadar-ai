import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

export interface StreamToast {
  id: number;
  text: string;
}

type StreamState = "connecting" | "live" | "offline";

/** Subscribes to /api/stream (Server-Sent Events) and keeps queries fresh. EventSource reconnects on its own;
 * we add a backoff reconnect for the case where the browser gives up (server restarted). */
export function useEventStream(enabled: boolean) {
  const qc = useQueryClient();
  const [state, setState] = useState<StreamState>("connecting");
  const [toasts, setToasts] = useState<StreamToast[]>([]);
  const retry = useRef(0);

  useEffect(() => {
    if (!enabled || typeof EventSource === "undefined") return;
    let es: EventSource | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let closed = false;

    const push = (text: string) => {
      const id = Date.now() + Math.random();
      setToasts((t) => [...t.slice(-2), { id, text }]);
      setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 6000);
    };

    const connect = () => {
      es = new EventSource("/api/stream");
      es.addEventListener("ready", () => {
        retry.current = 0;
        setState("live");
      });
      es.addEventListener("jobs.new", (ev) => {
        const data = JSON.parse((ev as MessageEvent).data);
        const n = data?.payload?.count ?? 1;
        push(`${n} new job${n === 1 ? "" : "s"} at ${data?.payload?.company ?? "a watched employer"}`);
        qc.invalidateQueries({ queryKey: ["jobs"] });
        qc.invalidateQueries({ queryKey: ["dashboard"] });
      });
      es.addEventListener("matches.updated", () => {
        qc.invalidateQueries({ queryKey: ["jobs"] });
        qc.invalidateQueries({ queryKey: ["dashboard"] });
        qc.invalidateQueries({ queryKey: ["job"] });
      });
      es.addEventListener("alert.new", (ev) => {
        const data = JSON.parse((ev as MessageEvent).data);
        push(`High-priority match: ${data?.payload?.title ?? "new job"}`);
        qc.invalidateQueries({ queryKey: ["alerts"] });
      });
      es.addEventListener("source.failed", () => qc.invalidateQueries({ queryKey: ["health"] }));
      es.onerror = () => {
        setState("offline");
        if (es && es.readyState === EventSource.CLOSED && !closed) {
          es.close();
          const delay = Math.min(30000, 1000 * 2 ** retry.current++);
          timer = setTimeout(connect, delay);
        }
      };
    };
    connect();
    return () => {
      closed = true;
      if (timer) clearTimeout(timer);
      es?.close();
    };
  }, [enabled, qc]);

  return { state, toasts };
}
