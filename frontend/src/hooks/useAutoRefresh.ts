import { useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";
import type { RefreshResult } from "../types/api";

/**
 * Keep jobs current without any setup: when the app opens (or the tab regains focus after a while), ask the
 * server to poll every employer not checked recently. On a fresh install the server first fills an empty
 * watchlist with well-known employers. Large first runs come back in parts (`remaining`), so keep calling
 * until nothing is left. Only admins may trigger collection; for anyone else this stays idle.
 */
export function useAutoRefresh(enabled: boolean) {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["auto-refresh"],
    queryFn: () => api.post<RefreshResult>("/sources/refresh"),
    enabled,
    retry: false,
    staleTime: 10 * 60_000,
    refetchOnWindowFocus: true,
    refetchInterval: (query) => ((query.state.data?.remaining ?? 0) > 0 && !query.state.error ? 1_000 : false),
  });
  const data = q.data;
  useEffect(() => {
    if (data && (data.sources > 0 || data.starter_added > 0)) {
      for (const key of ["jobs", "dashboard", "health", "companies", "sources", "alerts"]) {
        qc.invalidateQueries({ queryKey: [key] });
      }
    }
  }, [data, qc]);
  return { data, checking: q.isFetching, error: q.error };
}
