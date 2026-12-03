import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";
import type { Member, Role } from "../types/team";
import { useTeam } from "../hooks/useTeam";
import { Table } from "../components/teamUi";
import { Badge, Button, Card, Field, InlineError, Input, PageHeader, Select } from "../components/ui";

const ROLE_HELP: Record<Role, string> = {
  manager: "Everything in the team",
  bidder: "Works on assigned candidates only",
  reviewer: "Reviews and approves applications",
  candidate: "Their own profile and applications",
};

/** Managers add people (each with their own login; passwords are never shared), change roles and deactivate. */
export function TeamMembersPage() {
  const team = useTeam();
  const qc = useQueryClient();
  const [form, setForm] = useState({ email: "", display_name: "", role: "bidder" as Role, password: "", daily_target: "" });
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const reload = () => {
    qc.invalidateQueries({ queryKey: ["team-members"] });
    qc.invalidateQueries({ queryKey: ["team-me"] });
  };
  const patch = async (m: Member, body: Record<string, unknown>) => {
    setError(null);
    try {
      await api.patch(`/team/members/${m.user_id}`, body);
      reload();
    } catch (e) {
      setError(e);
    }
  };

  return (
    <div>
      <PageHeader title="Team members" subtitle="Each person signs in with their own account. Candidate passwords are never shared." />
      <Card title="Add a person" className="mb-4">
        <div className="grid gap-3 sm:grid-cols-5">
          <Field label="Email"><Input type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} /></Field>
          <Field label="Name"><Input value={form.display_name} onChange={(e) => setForm({ ...form, display_name: e.target.value })} /></Field>
          <Field label="Role" hint={ROLE_HELP[form.role]}>
            <Select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value as Role })}>
              <option value="bidder">Bidder</option><option value="reviewer">Reviewer</option>
              <option value="manager">Manager</option><option value="candidate">Candidate</option>
            </Select>
          </Field>
          <Field label="Initial password" hint="12+ characters; they can change it">
            <Input type="password" autoComplete="new-password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />
          </Field>
          <Field label="Daily target" hint="Bidders: verified applications/day">
            <Input type="number" min={0} value={form.daily_target} onChange={(e) => setForm({ ...form, daily_target: e.target.value })} />
          </Field>
        </div>
        <Button className="mt-3" variant="primary" busy={busy} disabled={!form.email} onClick={async () => {
          setBusy(true);
          setError(null);
          try {
            await api.post("/team/members", { ...form, password: form.password || null, display_name: form.display_name || null,
              daily_target: form.daily_target ? Number(form.daily_target) : null });
            setForm({ email: "", display_name: "", role: "bidder", password: "", daily_target: "" });
            reload();
          } catch (e) {
            setError(e);
          } finally {
            setBusy(false);
          }
        }}>Add to team</Button>
      </Card>
      <InlineError error={error} />
      <Table head={["Person", "Role", "Status", "Daily target", "Candidates", "Open work", ""]}>
        {team.members.map((m) => (
          <tr key={m.user_id} data-testid="member-row">
            <td className="px-3 py-2"><div className="font-medium">{m.display_name}</div><div className="text-xs text-slate-500">{m.email}</div></td>
            <td className="px-3 py-2">
              <Select aria-label={`Role of ${m.email}`} value={m.role} onChange={(e) => patch(m, { role: e.target.value })}>
                <option value="manager">Manager</option><option value="bidder">Bidder</option>
                <option value="reviewer">Reviewer</option><option value="candidate">Candidate</option>
              </Select>
            </td>
            <td className="px-3 py-2">{m.active ? <Badge tone="green">Active</Badge> : <Badge tone="red">Deactivated</Badge>}</td>
            <td className="px-3 py-2">
              <Input type="number" min={0} className="w-20" aria-label={`Daily target of ${m.email}`} defaultValue={m.daily_target ?? ""}
                onBlur={(e) => e.target.value !== String(m.daily_target ?? "") && patch(m, { daily_target: e.target.value ? Number(e.target.value) : null })} />
            </td>
            <td className="px-3 py-2">{m.role === "bidder" ? m.candidate_ids.length : "—"}</td>
            <td className="px-3 py-2">{m.open_assignments}</td>
            <td className="whitespace-nowrap px-3 py-2 text-right">
              {m.user_id !== team.me?.user.id && (
                <>
                  <Button size="sm" variant="ghost" onClick={() => patch(m, { active: !m.active })}>{m.active ? "Deactivate" : "Reactivate"}</Button>
                  <Button size="sm" variant="ghost" onClick={async () => {
                    const pw = window.prompt(`New password for ${m.email} (12+ characters). They will be signed out.`);
                    if (!pw) return;
                    try { await api.post(`/team/members/${m.user_id}/reset-password`, { password: pw }); } catch (e) { setError(e); }
                  }}>Reset password</Button>
                  <Button size="sm" variant="ghost" onClick={async () => {
                    if (!window.confirm(`Remove ${m.email} from the team? Their open work returns to the pool.`)) return;
                    try { await api.del(`/team/members/${m.user_id}`); reload(); } catch (e) { setError(e); }
                  }}>Remove</Button>
                </>
              )}
            </td>
          </tr>
        ))}
      </Table>
    </div>
  );
}
