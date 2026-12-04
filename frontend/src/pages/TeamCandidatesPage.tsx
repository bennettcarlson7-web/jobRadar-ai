import { useState } from "react";
import { useNavigate } from "react-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, qs } from "../services/api";
import type { TeamCandidate } from "../types/team";
import { useTeam } from "../hooks/useTeam";
import { useCandidate } from "../hooks/useCandidate";
import { Modal, Table } from "../components/teamUi";
import { Badge, Button, Empty, ErrorState, Field, InlineError, Input, Loading, PageHeader, Select, Textarea } from "../components/ui";

interface Compared {
  candidates: { id: number; label: string; internal_ref: string | null; headline: string | null; years_experience: number | null;
    target_seniority: string[]; desired_roles: string[]; work_arrangements: string[]; approved_skills: string[]; readiness: number;
    authorization_status: string; salary_min: number | null; salary_currency: string | null }[];
  common_skills: string[];
}

/** Candidate profiles: search, filter, completeness, authorization/consent and bidder access. */
export function TeamCandidatesPage() {
  const team = useTeam();
  const qc = useQueryClient();
  const nav = useNavigate();
  const { setCandidateId } = useCandidate();
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [picked, setPicked] = useState<number[]>([]);
  const [compare, setCompare] = useState<Compared | null>(null);
  const [editing, setEditing] = useState<TeamCandidate | null>(null);
  const [error, setError] = useState<unknown>(null);
  const q = useQuery({
    queryKey: ["team-candidates", search, status],
    queryFn: () => api.get<TeamCandidate[]>(`/team/candidates${qs({ q: search, authorization_status: status })}`),
  });
  const bidders = team.members.filter((m) => m.role === "bidder" && m.active);
  const reload = () => {
    qc.invalidateQueries({ queryKey: ["team-candidates"] });
    qc.invalidateQueries({ queryKey: ["candidates"] });
    qc.invalidateQueries({ queryKey: ["team-members"] });
  };

  return (
    <div>
      <PageHeader
        title={team.isManager ? "Candidates" : "Assigned candidates"}
        subtitle="Profiles the team works on. A profile is only matched and worked on after the candidate's consent is recorded."
        actions={
          <>
            {picked.length >= 2 && (
              <Button onClick={async () => { try { setCompare(await api.get<Compared>(`/team/candidates/compare?ids=${picked.join(",")}`)); } catch (e) { setError(e); } }}>
                Compare {picked.length}
              </Button>
            )}
            {team.isManager && <Button variant="primary" onClick={async () => {
              const label = window.prompt("Profile name (e.g. 'Ricky – backend')");
              if (!label) return;
              try {
                const c = await api.post<{ id: number }>("/candidates", { label });
                reload();
                setCandidateId(c.id);
                nav("/profile");
              } catch (e) { setError(e); }
            }}>New candidate</Button>}
          </>
        }
      />
      <div className="mb-3 grid gap-2 sm:grid-cols-3">
        <Input aria-label="Search candidates" placeholder="Search name, ID or headline" value={search} onChange={(e) => setSearch(e.target.value)} />
        {team.isManager && (
          <Select aria-label="Authorization" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">Any authorization</option><option value="authorized">Authorized</option>
            <option value="pending">Pending consent</option><option value="revoked">Revoked</option>
          </Select>
        )}
      </div>
      <InlineError error={error} />
      {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} /> : !q.data?.length ? (
        <Empty title="No candidates">{team.isManager ? "Create one, or upload a CV on the profile page." : "A manager assigns candidates to you."}</Empty>
      ) : (
        <Table head={["", "Candidate", "Authorization", "Readiness", "Missing", "Bidders", ""]}>
          {q.data.map((c) => (
            <tr key={c.id} data-testid="candidate-row">
              <td className="px-3 py-2"><input type="checkbox" aria-label={`Compare ${c.label}`} checked={picked.includes(c.id)}
                onChange={(e) => setPicked(e.target.checked ? [...picked, c.id].slice(-6) : picked.filter((x) => x !== c.id))} /></td>
              <td className="px-3 py-2"><div className="font-medium">{c.label}</div><div className="text-xs text-slate-500">{[c.internal_ref, c.headline].filter(Boolean).join(" · ") || "No headline yet"}</div></td>
              <td className="px-3 py-2">
                <Badge tone={c.authorization_status === "authorized" ? "green" : c.authorization_status === "revoked" ? "red" : "amber"}>{c.authorization_status}</Badge>
                {!c.active && <Badge tone="slate">paused</Badge>}
              </td>
              <td className="px-3 py-2">{c.readiness}%</td>
              <td className="px-3 py-2 text-xs text-slate-500">{c.missing.join(", ") || "—"}</td>
              <td className="px-3 py-2 text-xs">{c.bidder_ids.map((id) => team.memberName(id)).join(", ") || "—"}</td>
              <td className="whitespace-nowrap px-3 py-2 text-right">
                <Button size="sm" variant="ghost" onClick={() => nav(`/candidates/${c.id}/tracking`)}>Tracking</Button>
                <Button size="sm" variant="ghost" onClick={() => { setCandidateId(c.id); nav("/profile"); }}>Open profile</Button>
                {team.isManager && <Button size="sm" variant="ghost" onClick={() => setEditing(c)}>Access & consent</Button>}
              </td>
            </tr>
          ))}
        </Table>
      )}
      {editing && <AccessDialog c={editing} bidders={bidders} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); reload(); }} />}
      {compare && (
        <Modal title="Compare candidates" onClose={() => setCompare(null)}>
          <div className="max-h-[70vh] overflow-auto text-sm">
            <p className="mb-2 text-xs text-slate-500">Shared approved skills: {compare.common_skills.join(", ") || "none"}</p>
            <table className="w-full text-left text-xs">
              <tbody>
                {(["headline", "years_experience", "target_seniority", "desired_roles", "work_arrangements", "readiness", "authorization_status"] as const).map((k) => (
                  <tr key={k} className="border-t border-slate-100 dark:border-slate-800">
                    <th className="py-1 pr-2 font-medium capitalize">{k.replace("_", " ")}</th>
                    {compare.candidates.map((c) => <td key={c.id} className="py-1 pr-2">{Array.isArray(c[k]) ? (c[k] as string[]).join(", ") : String(c[k] ?? "—")}</td>)}
                  </tr>
                ))}
                <tr className="border-t border-slate-100 dark:border-slate-800"><th className="py-1 pr-2 font-medium">Approved skills</th>
                  {compare.candidates.map((c) => <td key={c.id} className="py-1 pr-2">{c.approved_skills.length}</td>)}</tr>
              </tbody>
            </table>
          </div>
        </Modal>
      )}
    </div>
  );
}

function AccessDialog({ c, bidders, onClose, onSaved }: { c: TeamCandidate; bidders: { user_id: number; display_name: string }[]; onClose: () => void; onSaved: () => void }) {
  const team = useTeam();
  const [status, setStatus] = useState(c.authorization_status);
  const [note, setNote] = useState(c.consent_note ?? "");
  const [active, setActive] = useState(c.active);
  const [target, setTarget] = useState(c.daily_target == null ? "" : String(c.daily_target));
  const [chosen, setChosen] = useState<number[]>(c.bidder_ids);
  const [account, setAccount] = useState(c.user_id == null ? "" : String(c.user_id));
  const [error, setError] = useState<unknown>(null);
  const candidateAccounts = team.members.filter((m) => m.role === "candidate");
  return (
    <Modal title={`Access and consent: ${c.label}`} onClose={onClose}>
      <div className="grid gap-3">
        <Field label="Authorization" hint="Record how the candidate agreed that the team applies on their behalf.">
          <Select value={status} onChange={(e) => setStatus(e.target.value as TeamCandidate["authorization_status"])}>
            <option value="pending">Pending consent</option><option value="authorized">Authorized</option><option value="revoked">Revoked</option>
          </Select>
        </Field>
        <Field label="Consent note"><Textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. Signed agreement on 1 Dec 2026" /></Field>
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} /> Active (paused profiles are hidden from bidders)</label>
        <Field label="Daily application target"><Input type="number" min={0} value={target} onChange={(e) => setTarget(e.target.value)} /></Field>
        <fieldset>
          <legend className="mb-1 text-sm font-medium">Bidders who may work on this candidate</legend>
          <div className="flex flex-wrap gap-3">
            {bidders.map((b) => (
              <label key={b.user_id} className="flex items-center gap-1.5 text-sm">
                <input type="checkbox" checked={chosen.includes(b.user_id)} onChange={(e) => setChosen(e.target.checked ? [...chosen, b.user_id] : chosen.filter((x) => x !== b.user_id))} />
                {b.display_name}
              </label>
            ))}
            {bidders.length === 0 && <span className="text-sm text-slate-500">No active bidders yet.</span>}
          </div>
        </fieldset>
        <Field label="Candidate login (optional)" hint="Lets the candidate review their profile and approve materials.">
          <Select value={account} onChange={(e) => setAccount(e.target.value)}>
            <option value="">None</option>
            {candidateAccounts.map((m) => <option key={m.user_id} value={m.user_id}>{m.email}</option>)}
          </Select>
        </Field>
      </div>
      <InlineError error={error} />
      <div className="mt-4 flex justify-end gap-2">
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="primary" onClick={async () => {
          setError(null);
          try {
            await api.patch(`/team/candidates/${c.id}`, {
              authorization_status: status, consent_note: note || null, active,
              daily_target: target ? Number(target) : null, user_id: account ? Number(account) : null,
            });
            await api.put(`/team/candidates/${c.id}/bidders`, { user_ids: chosen });
            onSaved();
          } catch (e) {
            setError(e);
          }
        }}>Save</Button>
      </div>
    </Modal>
  );
}
