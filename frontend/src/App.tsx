import { Route, Routes } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { api, ApiError } from "./services/api";
import type { Me } from "./types/api";
import { CandidateProvider } from "./hooks/useCandidate";
import { Layout } from "./components/Layout";
import { ErrorState, Loading } from "./components/ui";
import { LoginPage } from "./pages/LoginPage";
import { DashboardPage } from "./pages/DashboardPage";
import { FeedPage } from "./pages/FeedPage";
import { JobDetailPage } from "./pages/JobDetailPage";
import { CandidatesPage } from "./pages/CandidatesPage";
import { WatchlistPage } from "./pages/WatchlistPage";
import { ResumesPage } from "./pages/ResumesPage";
import { ApplicationsPage } from "./pages/ApplicationsPage";
import { AnalyticsPage } from "./pages/AnalyticsPage";
import { NotificationsPage } from "./pages/NotificationsPage";
import { SettingsPage } from "./pages/SettingsPage";
import { GuidePage } from "./pages/GuidePage";

export function App() {
  const me = useQuery({ queryKey: ["me"], queryFn: () => api.get<Me>("/auth/me"), retry: false });
  if (me.isLoading) return <Loading label="Starting JobRadar…" />;
  if (me.error instanceof ApiError && me.error.status === 401) return <LoginPage />;
  if (me.error || !me.data)
    return (
      <div className="mx-auto max-w-lg p-8">
        <ErrorState error={me.error} onRetry={() => me.refetch()} />
      </div>
    );
  return (
    <CandidateProvider>
      <Layout me={me.data}>
        <Routes>
          <Route path="/" element={<DashboardPage />} />
          <Route path="/jobs" element={<FeedPage />} />
          <Route path="/jobs/:id" element={<JobDetailPage />} />
          <Route path="/candidates" element={<CandidatesPage />} />
          <Route path="/watchlist" element={<WatchlistPage />} />
          <Route path="/resumes" element={<ResumesPage />} />
          <Route path="/applications" element={<ApplicationsPage />} />
          <Route path="/analytics" element={<AnalyticsPage />} />
          <Route path="/notifications" element={<NotificationsPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="/guide" element={<GuidePage />} />
          <Route path="*" element={<p className="text-sm text-slate-500">Page not found.</p>} />
        </Routes>
      </Layout>
    </CandidateProvider>
  );
}
