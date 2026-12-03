import { useState, type ReactNode } from "react";
import { NavLink, Link } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { useCandidate } from "../hooks/useCandidate";
import { useEventStream } from "../hooks/useEventStream";
import { useAutoRefresh } from "../hooks/useAutoRefresh";
import { relativeTime } from "../services/format";
import { api } from "../services/api";
import type { Me } from "../types/api";
import { cx } from "./ui";

// `profile`: only useful once a candidate profile exists, so hidden until then to keep the menu short.
const NAV = [
  { to: "/", label: "Dashboard", icon: "◎" },
  { to: "/jobs", label: "Live job feed", icon: "≋" },
  { to: "/applications", label: "Applications", icon: "▤", profile: true },
  { to: "/resumes", label: "Tailored resumes", icon: "❏", profile: true },
  { to: "/candidates", label: "Profile & CV", icon: "☺" },
  { to: "/watchlist", label: "Employer watchlist", icon: "⌂" },
  { to: "/notifications", label: "Notifications", icon: "✉", profile: true },
  { to: "/analytics", label: "Analytics", icon: "▥", profile: true },
  { to: "/settings", label: "Settings & health", icon: "⚙" },
  { to: "/guide", label: "How to use", icon: "?" },
];

export function Layout({ me, children }: { me: Me; children: ReactNode }) {
  const { candidates, candidateId, setCandidateId } = useCandidate();
  const { state, toasts } = useEventStream(true);
  const [open, setOpen] = useState(false);
  const refresh = useAutoRefresh(me.is_admin);
  const alerts = useQuery({
    queryKey: ["alerts", candidateId, "unread"],
    queryFn: () => api.get<{ unread: number }>(`/candidates/${candidateId}/alerts?unread_only=true&limit=200`),
    enabled: candidateId != null,
  });
  const unread = alerts.data?.unread ?? 0;

  return (
    <div className="flex min-h-full">
      <aside
        className={cx(
          "fixed inset-y-0 left-0 z-30 w-60 shrink-0 border-r border-slate-200 bg-white p-3 transition-transform dark:border-slate-800 dark:bg-slate-900 md:static md:translate-x-0",
          open ? "translate-x-0" : "-translate-x-full",
        )}
      >
        <Link to="/" className="mb-5 flex items-center gap-2 px-2 pt-1" onClick={() => setOpen(false)}>
          <img src="/radar.svg" alt="" className="h-6 w-6" />
          <span className="font-semibold text-slate-900 dark:text-white">JobRadar AI</span>
        </Link>
        <nav className="space-y-0.5" aria-label="Main">
          {NAV.filter((n) => !n.profile || candidates.length > 0).map((n) => (
            <NavLink
              key={n.to}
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
              <span className="min-w-0 flex-1 truncate" title={me.email}>{me.email}</span>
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
          {candidates.length > 0 ? (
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
            <Link to="/candidates" className="text-sm font-medium text-brand-600">
              Upload your CV
            </Link>
          )}
        </header>
        <main className="mx-auto w-full max-w-6xl flex-1 p-4 md:p-6">{children}</main>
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
