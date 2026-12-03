import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";

interface RematchStep {
  matched: number;
  total: number;
  done: number;
  next_offset: number | null;
}

/**
 * Re-score every job for a profile. The server works in rounds of about 20 seconds (so no request runs into
 * the host's time limit); this keeps asking for the next round and reports progress until all are done.
 */
export function useRematch() {
  const qc = useQueryClient();
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const mutation = useMutation({
    mutationFn: async (candidateId: number) => {
      let offset: number | null = 0;
      let matched = 0;
      let total = 0;
      setProgress(null);
      while (offset != null) {
        const step: RematchStep = await api.post<RematchStep>(
          `/candidates/${candidateId}/rematch${offset ? `?offset=${offset}` : ""}`,
        );
        matched += step.matched;
        total = step.total;
        offset = step.next_offset;
        setProgress({ done: step.done, total: step.total });
      }
      return { matched, total };
    },
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ["jobs"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
    },
  });
  return { ...mutation, progress };
}
