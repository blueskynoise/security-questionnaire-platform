import { lazy, Suspense } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { AppShell } from "./components/layout/AppShell";
import { NAV } from "./components/layout/nav";
import { ErrorState, LoadingBlock } from "./components/ui/Feedback";
import { can, hasRole, productName, useSession } from "./lib/session";
import { useProductTitle } from "./lib/title";
import { ChangePasswordPage } from "./pages/ChangePassword";
import { LoginPage } from "./pages/Login";
import { OverviewPage } from "./pages/Overview";
import { NotFoundPage, PlannedPage } from "./pages/Planned";
import { HistoryBatchPage, HistoryFilePage } from "./pages/history/ImportDetail";
import { HistoryImportsPage } from "./pages/history/Imports";
import { PastAnswersPage } from "./pages/history/PastAnswers";
import { ReviewPage } from "./pages/review/ReviewPage";
import { CorpusPage } from "./pages/knowledge/Corpus";
import { ImportPage } from "./pages/questionnaires/Import";
import { QuestionnairesPage } from "./pages/questionnaires/List";
import { WorkspacePage } from "./pages/questionnaires/Workspace";
import { SetupPage } from "./pages/Setup";
import { AccountPage } from "./pages/settings/Account";
import { AISettingsPage } from "./pages/settings/AISettings";
import { AuditPage } from "./pages/settings/Audit";
import { PeoplePage } from "./pages/settings/People";
import { ScopesPage } from "./pages/settings/Scopes";
import { SettingsLayout } from "./pages/settings/SettingsLayout";
import { WorkspaceSettingsPage } from "./pages/settings/Workspace";

// Few people open these two; load them on demand.
const BrandingSettingsPage = lazy(() => import("./pages/settings/branding").then((m) => ({ default: m.BrandingSettingsPage })));
const GalleryPage = lazy(() => import("./pages/Gallery").then((m) => ({ default: m.GalleryPage })));

/** An address that changed keeps working, with whatever it pointed at. */
function Moved({ to }: { to: string }) {
  const { search, hash } = useLocation();
  return <Navigate to={`${to}${search}${hash}`} replace />;
}

export function App() {
  const { data: session, isLoading, error, refetch } = useSession();
  useProductTitle(session ? productName(session) : "");
  if (isLoading) {
    return (
      <div className="mx-auto mt-24 max-w-sm">
        <LoadingBlock label="Loading workspace" />
      </div>
    );
  }
  if (error || !session) {
    return (
      <div className="mx-auto mt-24 max-w-md">
        <ErrorState title="Couldn't reach the workspace" error={error} onRetry={() => refetch()} />
      </div>
    );
  }
  if (session.setup_required) {
    return (
      <Routes>
        <Route path="*" element={<SetupPage session={session} />} />
      </Routes>
    );
  }
  if (!session.authenticated) {
    return (
      <Routes>
        <Route path="*" element={<LoginPage session={session} />} />
      </Routes>
    );
  }
  if (session.must_change_password) return <ChangePasswordPage session={session} />;

  const staff = hasRole(session, "admin", "compliance", "approver", "viewer");
  const planned = NAV.filter((i) => i.planned);
  const settingsHome = can.readSettings(session) ? "workspace" : can.readPeople(session) ? "people" : "account";
  return (
    <Routes>
      <Route path="/login" element={<Navigate to="/" replace />} />
      <Route element={<AppShell session={session} />}>
        <Route index element={staff ? <OverviewPage session={session} /> : <Navigate to="/my-requests" replace />} />
        <Route path="/questionnaires" element={<QuestionnairesPage session={session} />} />
        <Route path="/questionnaires/import/:documentId" element={<ImportPage session={session} />} />
        <Route path="/questionnaires/:questionnaireId" element={<WorkspacePage session={session} />} />
        <Route path="/imports" element={<HistoryImportsPage session={session} />} />
        <Route path="/imports/files/:documentId" element={<HistoryFilePage session={session} />} />
        <Route path="/imports/:batchId" element={<HistoryBatchPage session={session} />} />
        <Route path="/past-answers" element={<PastAnswersPage session={session} place="search" />} />
        <Route path="/past-answers/analysis" element={<PastAnswersPage session={session} place="analysis" />} />
        <Route path="/review" element={<ReviewPage session={session} />} />
        <Route path="/library" element={<CorpusPage session={session} />} />
        <Route path="/corpus" element={<Moved to="/library" />} />
        {planned.map((i) => (
          <Route key={i.to} path={i.to} element={<PlannedPage title={i.label} />} />
        ))}
        <Route path="/settings" element={<SettingsLayout session={session} />}>
          <Route index element={<Navigate to={settingsHome} replace />} />
          <Route path="workspace" element={<WorkspaceSettingsPage session={session} />} />
          <Route path="branding" element={<Suspense fallback={<LoadingBlock label="Loading branding" />}><BrandingSettingsPage session={session} /></Suspense>} />
          <Route path="people" element={<PeoplePage session={session} />} />
          <Route path="scopes" element={<ScopesPage session={session} />} />
          <Route path="ai" element={<AISettingsPage session={session} />} />
          <Route path="audit" element={<AuditPage session={session} />} />
          <Route path="account" element={<AccountPage session={session} />} />
          <Route path="components" element={<Suspense fallback={<LoadingBlock label="Loading component gallery" />}><GalleryPage /></Suspense>} />
        </Route>
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}
