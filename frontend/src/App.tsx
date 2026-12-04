import { Navigate, Route, Routes } from "react-router";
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
import { TeamProvider, useTeam } from "./hooks/useTeam";
import { TeamOverviewPage } from "./pages/TeamOverviewPage";
import { WorkspacePage } from "./pages/WorkspacePage";
import { AssignmentsPage } from "./pages/AssignmentsPage";
import { TeamApplicationsPage } from "./pages/TeamApplicationsPage";
import { ReviewsPage } from "./pages/ReviewsPage";
import { TeamMembersPage } from "./pages/TeamMembersPage";
import { TeamCandidatesPage } from "./pages/TeamCandidatesPage";
import { InterviewsPage, OperationsPage, PerformancePage } from "./pages/TeamMiscPages";
import { TrackingPage } from "./pages/TrackingPage";
import { CandidateTrackingPage } from "./pages/CandidateTrackingPage";
import { ActionCenterPage } from "./pages/ActionCenterPage";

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
    <TeamProvider>
      <CandidateProvider>
        <Layout me={me.data}>
          <TeamRoutes />
        </Layout>
      </CandidateProvider>
    </TeamProvider>
  );
}

/** Routes per role. The server enforces permissions; this only decides what each role's pages are. */
function TeamRoutes() {
  const { role, me } = useTeam();
  if (!me) return <Loading />;
  if (role === "none")
    return <p className="text-sm text-slate-500">Your access to this workspace has been removed. Ask a manager.</p>;
  const home =
    role === "manager" ? <TeamOverviewPage />
    : role === "bidder" ? <WorkspacePage />
    : role === "reviewer" ? <ReviewsPage />
    : <CandidatesPage />;
  return (
    <Routes>
      <Route path="/" element={home} />
      <Route path="/operations" element={<OperationsPage />} />
      <Route path="/dashboard" element={<DashboardPage />} />
      <Route path="/jobs" element={<FeedPage />} />
      <Route path="/jobs/:id" element={<JobDetailPage />} />
      <Route path="/candidates" element={role === "candidate" ? <Navigate to="/profile" replace /> : <TeamCandidatesPage />} />
      <Route path="/profile" element={<CandidatesPage />} />
      <Route path="/candidates/:id/tracking" element={<CandidateTrackingPage />} />
      <Route path="/tracking" element={<TrackingPage />} />
      <Route path="/actions" element={<ActionCenterPage />} />
      <Route path="/workspace" element={<WorkspacePage />} />
      <Route path="/assignments" element={<AssignmentsPage />} />
      <Route path="/opportunities" element={<AssignmentsPage bidderView />} />
      <Route path="/applications" element={<TeamApplicationsPage mine={role === "bidder"} />} />
      <Route path="/my-applications" element={<TeamApplicationsPage mine />} />
      <Route path="/applications/legacy" element={<ApplicationsPage />} />
      <Route path="/team" element={<TeamMembersPage />} />
      <Route path="/reviews" element={<ReviewsPage />} />
      <Route path="/interviews" element={<InterviewsPage />} />
      <Route path="/performance" element={<PerformancePage />} />
      <Route path="/watchlist" element={<WatchlistPage />} />
      <Route path="/resumes" element={<ResumesPage />} />
      <Route path="/analytics" element={<TeamOverviewPage analytics />} />
      <Route path="/analytics/candidate" element={<AnalyticsPage />} />
      <Route path="/notifications" element={<NotificationsPage />} />
      <Route path="/settings" element={<SettingsPage />} />
      <Route path="/guide" element={<GuidePage />} />
      <Route path="*" element={<p className="text-sm text-slate-500">Page not found.</p>} />
    </Routes>
  );
}
