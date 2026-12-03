import { useRef, useState, type DragEvent } from "react";
import { Link } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";
import type { AutofillResult, ResumeDocument, ResumeUploadResult } from "../types/api";
import { useCandidate } from "../hooks/useCandidate";
import { formatDateTime } from "../services/format";
import { Button, Card, InlineError, cx } from "../components/ui";

const ACCEPT = ".pdf,.docx,.txt,.md,.json";
const FIELD_LABELS: Record<string, string> = {
  full_name: "name",
  headline: "headline",
  summary: "summary",
  years_experience: "years of experience",
  "contact.email": "email",
  "contact.phone": "phone",
  "contact.links": "links",
  desired_roles: "desired role",
  target_seniority: "seniority",
  work_arrangements: "remote preference",
};

/**
 * Upload a CV and have the profile filled in from it. Without a profile, the upload creates one.
 * Afterwards every job is scored against the new profile.
 */
export function CvUpload({ big = false }: { big?: boolean }) {
  const qc = useQueryClient();
  const { candidateId, setCandidateId } = useCandidate();
  const fileRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [result, setResult] = useState<AutofillResult | null>(null);

  const rematch = useMutation({
    mutationFn: (id: number) => api.post<{ matched: number }>(`/candidates/${id}/rematch`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["jobs"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
    },
  });
  const upload = useMutation({
    mutationFn: (file: File) =>
      candidateId == null
        ? api.upload<ResumeUploadResult>("/candidates/from-resume", file, {
            timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC",
          })
        : api.upload<ResumeUploadResult>(`/candidates/${candidateId}/documents`, file),
    onSuccess: (r) => {
      setResult(r.autofill);
      if (candidateId !== r.candidate.id) setCandidateId(r.candidate.id);
      qc.setQueryData(["candidate", r.candidate.id], r.candidate);
      for (const key of ["candidates", "candidate", "documents", "versions"]) qc.invalidateQueries({ queryKey: [key] });
      rematch.mutate(r.candidate.id);
    },
  });

  const pick = (files: FileList | null | undefined) => {
    const f = files?.[0];
    if (f) upload.mutate(f);
  };
  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDragging(false);
    pick(e.dataTransfer.files);
  };

  return (
    <div className="space-y-3">
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        className={cx(
          "flex flex-col items-center justify-center gap-2 rounded-xl border-2 border-dashed text-center transition-colors",
          big ? "px-6 py-10" : "px-4 py-5",
          dragging ? "border-brand-500 bg-brand-50 dark:bg-brand-700/20" : "border-slate-300 dark:border-slate-700",
        )}
      >
        <input ref={fileRef} type="file" accept={ACCEPT} className="hidden" data-testid="cv-input" onChange={(e) => {
          pick(e.target.files);
          e.target.value = "";
        }} />
        {big && <div className="text-3xl" aria-hidden>📄</div>}
        <p className={cx("text-slate-700 dark:text-slate-300", big ? "text-base font-medium" : "text-sm")}>
          {upload.isPending
            ? "Reading your CV…"
            : candidateId == null
              ? "Upload your CV and your profile is filled in for you"
              : "Upload a newer CV to add anything missing from your profile"}
        </p>
        <Button variant="primary" onClick={() => fileRef.current?.click()} busy={upload.isPending}>
          Upload CV
        </Button>
        <p className="text-xs text-slate-500">or drop the file here · PDF, Word (.docx), text or JSON Resume · up to 4 MB</p>
      </div>
      <InlineError error={upload.error} />
      {result && (
        <CvResult result={result} scoring={rematch.isPending} scored={rematch.data?.matched} error={rematch.error}
                  onClose={() => setResult(null)} />
      )}
    </div>
  );
}

function CvResult({ result, scoring, scored, error, onClose }: {
  result: AutofillResult;
  scoring: boolean;
  scored?: number;
  error: unknown;
  onClose: () => void;
}) {
  const parts: string[] = [];
  const fields = result.filled_fields.map((f) => FIELD_LABELS[f]).filter(Boolean);
  if (fields.length) parts.push(fields.join(", "));
  if (result.added_skills) parts.push(`${result.added_skills} skill${result.added_skills === 1 ? "" : "s"}`);
  if (result.added_experiences) parts.push(`${result.added_experiences} role${result.added_experiences === 1 ? "" : "s"}`);
  const needsAuth = result.still_needed.includes("work_authorization");
  return (
    <div className="space-y-2 rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-sm text-emerald-900 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-200" role="status">
      <div className="flex items-start gap-2">
        <span aria-hidden>✓</span>
        <div className="flex-1">
          {parts.length ? (
            <>
              <span className="font-medium">Profile filled from your CV:</span> {parts.join(" · ")}.
            </>
          ) : (
            <span className="font-medium">Your profile already had everything in this CV.</span>
          )}
          {result.created_resume_version && <> A master resume was created, so you can tailor it to any job.</>}
        </div>
        <button type="button" className="text-emerald-700 hover:underline dark:text-emerald-300" onClick={onClose} aria-label="Dismiss">
          ×
        </button>
      </div>
      <div className="pl-5">
        {scoring ? (
          "Scoring every job against your profile…"
        ) : scored != null ? (
          <>
            {scored} jobs scored.{" "}
            <Link to="/jobs" className="font-medium underline">See your best matches →</Link>
          </>
        ) : error ? (
          "Couldn't score jobs just now; use Re-run matching below."
        ) : null}
      </div>
      {(needsAuth || result.warnings.length > 0) && (
        <ul className="list-disc space-y-1 pl-10 text-amber-900 dark:text-amber-200">
          {needsAuth && (
            <li>
              <a href="#work-authorization" className="font-medium underline">Add your work authorization</a>: a CV never states
              it, and without it jobs are marked "needs review" instead of eligible.
            </li>
          )}
          {result.warnings.map((w, i) => <li key={i}>{w}</li>)}
        </ul>
      )}
    </div>
  );
}

/** The CVs uploaded to this profile: download or remove. */
export function CvList({ candidateId }: { candidateId: number }) {
  const qc = useQueryClient();
  const docs = useQuery({
    queryKey: ["documents", candidateId],
    queryFn: () => api.get<ResumeDocument[]>(`/candidates/${candidateId}/documents`),
  });
  const del = useMutation({
    mutationFn: (id: number) => api.del(`/candidates/${candidateId}/documents/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["documents", candidateId] }),
  });
  if (!docs.data?.length) return null;
  return (
    <div>
      <div className="mb-1 text-xs font-medium text-slate-500">Uploaded CVs</div>
      <ul className="divide-y divide-slate-200 text-sm dark:divide-slate-800">
        {docs.data.map((d) => (
          <li key={d.id} className="flex flex-wrap items-center gap-2 py-1.5">
            <span className="font-medium">{d.filename}</span>
            <span className="text-xs text-slate-500">{formatDateTime(d.uploaded_at)}</span>
            <div className="flex-1" />
            <a className="text-xs text-brand-600 hover:underline" href={`/api/candidates/${candidateId}/documents/${d.id}/original`}>
              Download
            </a>
            <button type="button" className="text-xs text-slate-500 hover:text-rose-600" onClick={() => del.mutate(d.id)}>
              Remove file
            </button>
          </li>
        ))}
      </ul>
      <InlineError error={del.error} />
    </div>
  );
}

export function CvCard({ candidateId }: { candidateId: number }) {
  return (
    <Card title="Your CV">
      <CvUpload />
      <div className="mt-3">
        <CvList candidateId={candidateId} />
      </div>
      <p className="mt-2 text-xs text-slate-500">
        Skills and roles from your CV are added as approved. Anything you typed yourself is never overwritten. Remove
        anything that's wrong below.
      </p>
    </Card>
  );
}
