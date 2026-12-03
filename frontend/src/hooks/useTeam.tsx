import { createContext, useContext, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../services/api";
import type { Member, Role, TeamMe } from "../types/team";

interface Ctx {
  me: TeamMe | null;
  role: Role | "none";
  isManager: boolean;
  /** Navigation keys the server allows for this role (the server enforces every permission itself). */
  can: (navKey: string) => boolean;
  members: Member[];
  memberName: (id: number | null | undefined) => string;
}

const TeamContext = createContext<Ctx | null>(null);

export function TeamProvider({ children }: { children: ReactNode }) {
  const me = useQuery({ queryKey: ["team-me"], queryFn: () => api.get<TeamMe>("/team/me"), refetchInterval: 60_000 });
  const role = me.data?.role ?? "none";
  const members = useQuery({
    queryKey: ["team-members"],
    queryFn: () => api.get<Member[]>("/team/members"),
    enabled: role === "manager" || role === "reviewer",
  });
  const list = members.data ?? [];
  const value: Ctx = {
    me: me.data ?? null,
    role,
    isManager: role === "manager",
    can: (key) => (me.data?.nav ?? []).includes(key),
    members: list,
    memberName: (id) => (id == null ? "—" : (list.find((m) => m.user_id === id)?.display_name ?? `#${id}`)),
  };
  return <TeamContext.Provider value={value}>{children}</TeamContext.Provider>;
}

export function useTeam(): Ctx {
  const ctx = useContext(TeamContext);
  if (!ctx) throw new Error("useTeam must be used inside TeamProvider");
  return ctx;
}
