import { useState } from "react";
import { Link } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";
import type { AutofillResult, Readiness, ResumeUploadResult } from "../types/api";
import { useRematch } from "../hooks/useRematch";
import { Button, Card, InlineError, cx } from "../components/ui";
import { CvResult } from "./CvUpload";

export function useReadiness(candidateId: number | null) {
  return useQuery({
    queryKey: ["readiness", candidateId],
    queryFn: () => api.get<Readiness>(`/candidates/${candidateId}/readiness`),
    enabled: candidateId != null,
  });
}

/** Profile readiness: a score, what's missing, and a one-click fill from a CV that was stored but never applied. */
export function ReadinessCard({ candidateId, compact = false }: { candidateId: number; compact?: boolean }) {
  const qc = useQueryClient();
  const q = useReadiness(candidateId);
  const rematch = useRematch();
  const [result, setResult] = useState<AutofillResult | null>(null);
  const fill = useMutation({
    mutationFn: (docId: number) => api.post<ResumeUploadResult>(`/candidates/${candidateId}/documents/${docId}/fill`),
    onSuccess: (r) => {
      setResult(r.autofill);
      for (const key of ["candidate", "candidates", "documents", "versions", "readiness"]) qc.invalidateQueries({ queryKey: [key] });
      rematch.mutate(candidateId);
    },
  });
  const r = q.data;
  if (!r) return null;
  if (r.ready && !result && compact) return null;
  const pending = r.pending_document;
  const missing = r.checks.filter((c) => !c.done);
  return (
    <Card
      title={
        <span className="flex items-center gap-2">
          Profile readiness
          <span className={cx("rounded-full px-2 py-0.5 text-xs font-semibold",
            r.score >= 80 ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300"
              : r.score >= 50 ? "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300"
                : "bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300")}>
            {r.score}%
          </span>
        </span>
      }
      action={compact ? <Link to="/candidates" className="text-sm text-brand-600 hover:underline">Open profile</Link> : undefined}
    >
      <div className="h-1.5 overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800">
        <div className="h-full bg-brand-600" style={{ width: `${r.score}%` }} />
      </div>
      {pending && !result && (
        <div className="mt-3 flex flex-wrap items-center gap-3 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-200">
          <span className="flex-1">
            Your CV <b>{pending.filename}</b> was read ({pending.skills} skills, {pending.experiences} roles) but never added
            to your profile, so matching can't use it yet.
          </span>
          <Button variant="primary" onClick={() => fill.mutate(pending.id)} busy={fill.isPending}>
            Fill my profile from it
          </Button>
        </div>
      )}
      <InlineError error={fill.error} />
      {result && (
        <div className="mt-3">
          <CvResult result={result} scoring={rematch.isPending} progress={rematch.progress} scored={rematch.data?.matched}
                    error={rematch.error} onClose={() => setResult(null)} />
        </div>
      )}
      <ul className={cx("mt-3 grid gap-1.5 text-sm", !compact && "sm:grid-cols-2")}>
        {(compact ? missing : r.checks).map((c) => (
          <li key={c.key} className="flex items-start gap-2">
            <span aria-hidden className={c.done ? "text-emerald-600" : "text-slate-400"}>{c.done ? "✓" : "○"}</span>
            <span>
              <span className={c.done ? "text-slate-700 dark:text-slate-300" : "font-medium"}>{c.label}</span>
              <span className="text-slate-500"> · {c.detail}</span>
            </span>
          </li>
        ))}
      </ul>
    </Card>
  );
}
