import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";
import { relativeTime } from "../services/format";
import type { Connection, MailStatus } from "../types/tracking";
import { Modal } from "../components/teamUi";
import { Badge, Button, Card, Field, InlineError, Input, Notice, Textarea } from "../components/ui";

const STATUS_TONE: Record<string, "green" | "amber" | "red" | "slate"> = {
  active: "green", needs_reauth: "amber", error: "red", revoked: "slate",
};
const STATUS_TEXT: Record<string, string> = {
  active: "Connected", needs_reauth: "Reconnect needed", error: "Sync failing", revoked: "Disconnected",
};

/** A candidate's mailbox connections. Only the candidate can connect (explicit consent); managers see health
 * and can disconnect. Nothing is ever sent from the mailbox: access is read-only. */
export function MailboxPanel({ candidateId }: { candidateId: number }) {
  const qc = useQueryClient();
  const status = useQuery({ queryKey: ["mail-status"], queryFn: () => api.get<MailStatus>("/mail/status") });
  const q = useQuery({
    queryKey: ["mail-connections", candidateId],
    queryFn: () => api.get<{ can_connect: boolean; connections: Connection[] }>(`/mail/candidates/${candidateId}/connections`),
  });
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const reload = () => qc.invalidateQueries({ queryKey: ["mail-connections", candidateId] });
  const connect = async (provider: "gmail" | "outlook") => {
    setError(null);
    setBusy(provider);
    try {
      const r = await api.post<{ url: string }>(`/mail/connect/${provider}`, { candidate_id: candidateId });
      window.location.assign(r.url);
    } catch (e) {
      setError(e);
      setBusy(null);
    }
  };
  const s = status.data;
  const conns = q.data?.connections ?? [];
  const byProvider = (p: string) => conns.find((c) => c.provider === p && c.status !== "revoked");
  return (
    <Card title="Mailbox tracking" className="mb-4">
      <p className="mb-2 text-sm text-slate-600 dark:text-slate-400">
        Connect the mailbox you apply from so confirmations, interview invitations and replies update your
        applications automatically. Access is read-only, only recruitment-related messages are read, and you can
        disconnect at any time. JobRadar never sends email or accepts interviews for you.
      </p>
      {s && !s.encryption && <Notice tone="amber">Mailbox connections are not enabled on this server yet (encryption key missing).</Notice>}
      <ul className="my-2 space-y-2 text-sm" data-testid="mailboxes">
        {conns.map((c) => (
          <li key={c.id} className="flex flex-wrap items-center justify-between gap-2">
            <span>
              <span className="font-medium capitalize">{c.provider}</span> · {c.email}{" "}
              <Badge tone={STATUS_TONE[c.status]}>{STATUS_TEXT[c.status]}</Badge>
              <span className="text-xs text-slate-500">
                {" "}· last sync {c.last_success_at ? relativeTime(c.last_success_at) : "never"} · {c.messages_synced} messages
                {c.push ? " · instant updates" : c.status === "active" ? " · checked every few minutes" : ""}
              </span>
              {c.last_error && c.status !== "active" && <span className="block text-xs text-red-600">{c.last_error}</span>}
            </span>
            {c.status !== "revoked" && (
              <span className="flex gap-1">
                <Button size="sm" busy={busy === `sync${c.id}`} onClick={async () => {
                  setBusy(`sync${c.id}`);
                  try { await api.post(`/mail/connections/${c.id}/sync`); reload(); } catch (e) { setError(e); } finally { setBusy(null); }
                }}>Sync now</Button>
                <Button size="sm" variant="ghost" onClick={async () => {
                  const purge = window.confirm("Disconnect this mailbox?\n\nOK also deletes the stored email excerpts. Cancel keeps them (only the connection is removed).");
                  try { await api.del(`/mail/connections/${c.id}?purge=${purge}`); reload(); } catch (e) { setError(e); }
                }}>Disconnect</Button>
              </span>
            )}
          </li>
        ))}
        {conns.length === 0 && <li className="text-slate-500">No mailbox connected.</li>}
      </ul>
      {q.data?.can_connect ? (
        <div className="flex flex-wrap gap-2">
          {/* Only providers set up on this server are offered (e.g. a Gmail-only deployment hides Outlook). */}
          {s && !s.providers.gmail && !s.providers.outlook && (
            <p className="text-xs text-slate-500">Mailbox connection is not set up on this server yet.</p>
          )}
          {(["gmail", "outlook"] as const).filter((p) => s?.providers[p]).map((p) => (
            <Button key={p} size="sm" variant={byProvider(p) ? "secondary" : "primary"} busy={busy === p}
              disabled={!s?.encryption} onClick={() => connect(p)}>
              {byProvider(p)?.status === "needs_reauth" ? `Reconnect ${p === "gmail" ? "Gmail" : "Outlook"}`
                : byProvider(p) ? `Reconnect ${p === "gmail" ? "Gmail" : "Outlook"}` : `Connect ${p === "gmail" ? "Gmail" : "Outlook"}`}
            </Button>
          ))}
        </div>
      ) : (
        <p className="text-xs text-slate-500">Only the candidate can connect their own mailbox, from their candidate account.</p>
      )}
      <InlineError error={error} />
      <AddEmailButton candidateId={candidateId} />
    </Card>
  );
}

/** Paste or forward a recruitment email by hand: it goes through the same classification and matching. */
export function AddEmailButton({ candidateId, applicationId, label = "Add an email by hand" }: {
  candidateId: number; applicationId?: number; label?: string;
}) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [f, setF] = useState({ from_address: "", from_name: "", subject: "", body: "", received_at: "" });
  const [result, setResult] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  return (
    <>
      <Button size="sm" variant="ghost" className="mt-2" onClick={() => { setOpen(true); setResult(null); }}>{label}</Button>
      {open && (
        <Modal title="Add a recruitment email" onClose={() => setOpen(false)}>
          <div className="grid gap-2 sm:grid-cols-2">
            <Field label="From (email)"><Input value={f.from_address} onChange={(e) => setF({ ...f, from_address: e.target.value })} /></Field>
            <Field label="Sender name"><Input value={f.from_name} onChange={(e) => setF({ ...f, from_name: e.target.value })} /></Field>
            <Field label="Subject" className="sm:col-span-2"><Input value={f.subject} onChange={(e) => setF({ ...f, subject: e.target.value })} /></Field>
            <Field label="Received" hint="Leave empty for now"><Input type="datetime-local" value={f.received_at} onChange={(e) => setF({ ...f, received_at: e.target.value })} /></Field>
            <Field label="Message" className="sm:col-span-2"><Textarea rows={6} value={f.body} onChange={(e) => setF({ ...f, body: e.target.value })} /></Field>
          </div>
          {result && (
            <p className="mt-2 rounded-lg bg-slate-50 p-2 text-sm dark:bg-slate-900" data-testid="email-result">
              {result.duplicate ? "This email was already added." :
                result.effect === "applied" ? "Application updated." :
                result.review_item_id || result.effect === "pending_review" ? "Needs a decision: see the Action center." :
                result.result === "ignored" ? "Not recruitment-related; nothing changed." : "Recorded in the timeline."}
            </p>
          )}
          <InlineError error={error} />
          <div className="mt-3 flex justify-end gap-2">
            <Button onClick={() => setOpen(false)}>Close</Button>
            <Button variant="primary" busy={busy} disabled={!f.from_address || !f.subject || !f.body} onClick={async () => {
              setBusy(true);
              setError(null);
              try {
                const r = await api.post<Record<string, unknown>>(`/tracking/candidates/${candidateId}/emails`, {
                  ...f, received_at: f.received_at ? new Date(f.received_at).toISOString() : null,
                  application_id: applicationId ?? null,
                });
                setResult(r);
                qc.invalidateQueries({ queryKey: ["tracking-rows"] });
                qc.invalidateQueries({ queryKey: ["timeline"] });
                qc.invalidateQueries({ queryKey: ["tracking-reviews"] });
              } catch (e) {
                setError(e);
              } finally {
                setBusy(false);
              }
            }}>Process email</Button>
          </div>
        </Modal>
      )}
    </>
  );
}
