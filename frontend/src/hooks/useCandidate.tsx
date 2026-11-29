import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../services/api";
import type { CandidateBase } from "../types/api";

const KEY = "jobradar.candidateId";

interface Ctx {
  candidates: CandidateBase[];
  candidateId: number | null;
  candidate: CandidateBase | null;
  setCandidateId: (id: number | null) => void;
  isLoading: boolean;
  error: unknown;
}

const CandidateContext = createContext<Ctx | null>(null);

function readStored(): number | null {
  try {
    const v = localStorage.getItem(KEY);
    return v ? Number(v) : null;
  } catch {
    return null;
  }
}

export function CandidateProvider({ children }: { children: ReactNode }) {
  const [stored, setStored] = useState<number | null>(readStored);
  const query = useQuery({ queryKey: ["candidates"], queryFn: () => api.get<CandidateBase[]>("/candidates") });
  const candidates = useMemo(() => query.data ?? [], [query.data]);

  const candidateId = useMemo(() => {
    if (!candidates.length) return null;
    return candidates.some((c) => c.id === stored) ? stored : candidates[0].id;
  }, [candidates, stored]);

  const setCandidateId = useCallback((id: number | null) => {
    setStored(id);
    try {
      if (id == null) localStorage.removeItem(KEY);
      else localStorage.setItem(KEY, String(id));
    } catch {
      /* storage unavailable: selection lasts for this session only */
    }
  }, []);

  useEffect(() => {
    if (candidateId != null && candidateId !== stored) setCandidateId(candidateId);
  }, [candidateId, stored, setCandidateId]);

  const value: Ctx = {
    candidates,
    candidateId,
    candidate: candidates.find((c) => c.id === candidateId) ?? null,
    setCandidateId,
    isLoading: query.isLoading,
    error: query.error,
  };
  return <CandidateContext.Provider value={value}>{children}</CandidateContext.Provider>;
}

export function useCandidate(): Ctx {
  const ctx = useContext(CandidateContext);
  if (!ctx) throw new Error("useCandidate must be used inside CandidateProvider");
  return ctx;
}
