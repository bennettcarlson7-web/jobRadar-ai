import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";
import { useCandidate } from "../hooks/useCandidate";
import { Button, Card, Field, InlineError, Input, Select, Textarea } from "../components/ui";

export function ImportJobDialog({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const nav = useNavigate();
  const { candidateId } = useCandidate();
  const [mode, setMode] = useState<"url" | "text">("url");
  const [form, setForm] = useState({ url: "", title: "", company: "", description: "", apply_url: "", location: "", workplace_type: "unknown" });
  const imp = useMutation({
    mutationFn: () =>
      api.post<{ posting_id: number; created: boolean }>(
        "/jobs/import",
        mode === "url"
          ? { url: form.url, candidate_id: candidateId, company: form.company || undefined }
          : { ...form, url: undefined, candidate_id: candidateId },
      ),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ["jobs"] });
      onClose();
      nav(`/jobs/${r.posting_id}`);
    },
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    imp.mutate();
  };
  const upd = (k: keyof typeof form) => (e: { target: { value: string } }) => setForm((f) => ({ ...f, [k]: e.target.value }));
  return (
    <Card title="Import a job" action={<Button size="sm" variant="ghost" onClick={onClose}>Close</Button>}>
      <div className="mb-3 flex gap-2 text-sm">
        <Button size="sm" variant={mode === "url" ? "primary" : "secondary"} onClick={() => setMode("url")}>From a URL</Button>
        <Button size="sm" variant={mode === "text" ? "primary" : "secondary"} onClick={() => setMode("text")}>Paste description</Button>
      </div>
      <form onSubmit={submit} className="grid gap-3 sm:grid-cols-2">
        {mode === "url" ? (
          <>
            <Field label="Job URL" className="sm:col-span-2" hint="Greenhouse, Lever and Ashby links use their official APIs; other pages are read once (public pages only).">
              <Input type="url" required value={form.url} onChange={upd("url")} placeholder="https://…" />
            </Field>
            <Field label="Company (optional)">
              <Input value={form.company} onChange={upd("company")} />
            </Field>
          </>
        ) : (
          <>
            <Field label="Job title"><Input required value={form.title} onChange={upd("title")} /></Field>
            <Field label="Company"><Input required value={form.company} onChange={upd("company")} /></Field>
            <Field label="Location"><Input value={form.location} onChange={upd("location")} /></Field>
            <Field label="Work arrangement">
              <Select value={form.workplace_type} onChange={upd("workplace_type")}>
                <option value="unknown">Not stated</option>
                <option value="remote">Remote</option>
                <option value="hybrid">Hybrid</option>
                <option value="onsite">On-site</option>
              </Select>
            </Field>
            <Field label="Application URL" className="sm:col-span-2"><Input type="url" value={form.apply_url} onChange={upd("apply_url")} /></Field>
            <Field label="Description" className="sm:col-span-2">
              <Textarea required rows={8} value={form.description} onChange={upd("description")} />
            </Field>
          </>
        )}
        <div className="sm:col-span-2">
          <InlineError error={imp.error} />
          <Button type="submit" variant="primary" busy={imp.isPending}>Import and analyze</Button>
        </div>
      </form>
    </Card>
  );
}
