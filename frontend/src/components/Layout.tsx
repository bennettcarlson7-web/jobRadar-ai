import { useState, type ReactNode } from "react";
import { NavLink, Link } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { useCandidate } from "../hooks/useCandidate";
import { useEventStream } from "../hooks/useEventStream";
import { useAutoRefresh } from "../hooks/useAutoRefresh";
import { relativeTime } from "../services/format";
import { api } from "../services/api";
import type { Me } from "../types/api";
import { useTeam } from "../hooks/useTeam";
import { cx } from "./ui";

// Navigation per role. `key` must be in the server's nav list for the signed-in role (GET /api/team/me);
// the server enforces every permission itself, this only hides what a role cannot use.
const NAV = [
  // Manager
  { key: "overview", to: "/", label: "Overview", icon: "◎" },
  { key: "tracker", to: "/tracking", label: "Live tracker", icon: "◉" },
  { key: "actions", to: "/actions", label: "Action center", icon: "☑" },
  { key: "operations", to: "/operations", label: "Daily operations", icon: "☀" },
  { key: "candidates", to: "/candidates", label: "Candidates", icon: "☺" },
  { key: "opportunities", to: "/jobs", label: "Live opportunities", icon: "≋" },
  { key: "assignments", to: "/assignments", label: "Assignments", icon: "⇄" },
  { key: "applications", to: "/applications", label: "Applications", icon: "▤" },
  { key: "team", to: "/team", label: "Team members", icon: "♟" },
  { key: "reviews", to: "/reviews", label: "Quality reviews", icon: "✓" },
  { key: "interviews", to: "/interviews", label: "Interviews", icon: "☏" },
  { key: "analytics", to: "/analytics", label: "Analytics", icon: "▥" },
  { key: "watchlist", to: "/watchlist", label: "Employer watchlist", icon: "⌂" },
  // Bidder
  { key: "workspace", to: "/workspace", label: "My workspace", icon: "◧" },
  { key: "my-candidates", to: "/candidates", label: "Assigned candidates", icon: "☺" },
  { key: "my-opportunities", to: "/opportunities", label: "My opportunities", icon: "≋" },
  { key: "my-applications", to: "/my-applications", label: "My applications", icon: "▤" },
  { key: "my-performance", to: "/performance", label: "My performance", icon: "▥" },
  // Candidate account
  { key: "my-profile", to: "/profile", label: "My profile", icon: "☺" },
  // Everyone
  { key: "notifications", to: "/notifications", label: "Notifications", icon: "✉" },
  { key: "settings", to: "/settings", label: "Settings", icon: "⚙" },
  { key: "*", to: "/guide", label: "How to use", icon: "?" },
];

export function Layout({ me, children }: { me: Me; children: ReactNode }) {
  const { candidates, candidateId, setCandidateId } = useCandidate();
  const team = useTeam();
  const { state, toasts } = useEventStream(true);
  const [open, setOpen] = useState(false);
  const refresh = useAutoRefresh(team.role === "manager" || team.role === "bidder");
  const alerts = useQuery({
    queryKey: ["alerts", candidateId, "unread"],
    queryFn: () => api.get<{ unread: number }>(`/candidates/${candidateId}/alerts?unread_only=true&limit=200`),
    enabled: candidateId != null,
  });
  const unread = (alerts.data?.unread ?? 0) + (team.me?.unread_notifications ?? 0);

  return (
    <div className="flex min-h-full">
      <aside
        className={cx(
          "fixed inset-y-0 left-0 z-30 w-60 overflow-y-auto pb-20 shrink-0 border-r border-slate-200 bg-white p-3 transition-transform dark:border-slate-800 dark:bg-slate-900 md:static md:translate-x-0",
          open ? "translate-x-0" : "-translate-x-full",
        )}
      >
        <Link to="/" className="mb-5 flex items-center gap-2 px-2 pt-1" onClick={() => setOpen(false)}>
          <img src="/radar.svg" alt="" className="h-6 w-6" />
          <span className="font-semibold text-slate-900 dark:text-white">JobRadar AI</span>
        </Link>
        {team.me?.organization && (
          <div className="mb-3 px-2 text-xs text-slate-500" data-testid="org-role">
            <div className="truncate font-medium text-slate-700 dark:text-slate-300">{team.me.organization.name}</div>
            <div className="capitalize">{team.role === "none" ? "No access" : team.role}</div>
          </div>
        )}
        <nav className="space-y-0.5" aria-label="Main">
          {NAV.filter((n) => n.key === "*" || team.can(n.key)).map((n) => (
            <NavLink
              key={n.key}
              to={n.to}
              end={n.to === "/"}
              onClick={() => setOpen(false)}
              className={({ isActive }) =>
                cx(
                  "focus-ring flex items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-sm",
                  isActive
                    ? "bg-brand-50 font-medium text-brand-700 dark:bg-brand-700/20 dark:text-brand-100"
                    : "text-slate-600 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800",
                )
              }
            >
              <span aria-hidden className="w-4 text-center">{n.icon}</span>
              <span className="flex-1">{n.label}</span>
              {n.to === "/notifications" && unread > 0 && (
                <span className="rounded-full bg-brand-600 px-1.5 text-xs font-semibold text-white">{unread}</span>
              )}
            </NavLink>
          ))}
        </nav>
        <div className="absolute inset-x-3 bottom-3 text-xs text-slate-500">
          <div className="flex items-center gap-1.5">
            <span
              className={cx("h-2 w-2 rounded-full", state === "live" ? "bg-emerald-500" : state === "connecting" ? "bg-amber-400" : "bg-rose-500")}
            />
            {state === "live" ? "Live updates on" : state === "connecting" ? "Connecting…" : "Live updates reconnecting"}
          </div>
          {me.auth_mode === "local" ? (
            <div className="mt-1 truncate">Local mode (this computer only)</div>
          ) : (
            <div className="mt-1 flex items-center gap-2">
              <span className="min-w-0 flex-1 truncate" title={me.email}>{team.me?.user.display_name ?? me.email}</span>
              <button
                type="button"
                className="focus-ring shrink-0 rounded text-slate-500 hover:text-brand-600 hover:underline"
                onClick={async () => {
                  try {
                    await api.post("/auth/logout");
                  } finally {
                    window.location.assign("/");
                  }
                }}
              >
                Sign out
              </button>
            </div>
          )}
        </div>
      </aside>
      {open && <div className="fixed inset-0 z-20 bg-black/30 md:hidden" onClick={() => setOpen(false)} />}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-10 flex items-center gap-3 border-b border-slate-200 bg-white/90 px-4 py-2.5 backdrop-blur dark:border-slate-800 dark:bg-slate-900/90">
          <button className="focus-ring rounded-md p-1 md:hidden" aria-label="Open menu" onClick={() => setOpen(true)}>
            ☰
          </button>
          <div className="min-w-0 flex-1">
            <RefreshStatus {...refresh} />
          </div>
          {team.role === "candidate" ? null : candidates.length > 0 ? (
            <label className="flex items-center gap-2 text-sm">
              <span className="hidden text-slate-500 sm:inline">Candidate</span>
              <select
                aria-label="Candidate"
                className="focus-ring rounded-lg border border-slate-300 bg-white px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-900"
                value={candidateId ?? ""}
                onChange={(e) => setCandidateId(Number(e.target.value))}
              >
                {candidates.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.label}
                  </option>
                ))}
              </select>
            </label>
          ) : (
            team.isManager && (
              <Link to="/profile" className="text-sm font-medium text-brand-600">
                Add a candidate CV
              </Link>
            )
          )}
        </header>
        <main className="mx-auto w-full max-w-7xl flex-1 p-4 md:p-6">{children}</main>
      </div>

      <div className="fixed bottom-4 right-4 z-40 space-y-2" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} className="rounded-lg bg-slate-900 px-3 py-2 text-sm text-white shadow-lg dark:bg-white dark:text-slate-900">
            {t.text}
          </div>
        ))}
      </div>
    </div>
  );
}

function RefreshStatus({ data, checking, error }: ReturnType<typeof useAutoRefresh>) {
  let text: string | null = null;
  if (checking) {
    const left = data?.remaining ? ` (${data.remaining} left)` : "";
    text = data?.refreshed === false && data.pending_analysis > 0
      ? `Analyzing ${data.pending_analysis} new jobs…`
      : `Checking employers for new jobs${left}…`;
  } else if (error) {
    text = "Couldn't check for new jobs just now";
  } else if (data?.last_checked_at) {
    text = `${data.sources_total} employers · checked ${relativeTime(data.last_checked_at)}`;
  }
  if (!text) return null;
  return (
    <Link to="/watchlist" className="flex items-center gap-2 truncate text-xs text-slate-500 hover:text-brand-600" aria-live="polite">
      <span className={cx("h-2 w-2 shrink-0 rounded-full", checking ? "animate-pulse bg-amber-400" : error ? "bg-rose-500" : "bg-emerald-500")} />
      <span className="truncate">{text}</span>
    </Link>
  );
}
