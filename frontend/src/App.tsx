import { BrowserRouter, Navigate, Outlet, Route, Routes, useLocation } from "react-router-dom";
import { Toaster } from "sonner";
import { AppShell } from "@/components/layout/AppShell";
import { TooltipProvider } from "@/components/ui/tooltip";
import { AuthProvider, useAuth } from "@/context/AuthContext";
import { AccountsPage } from "@/pages/AccountsPage";
import { DashboardPage } from "@/pages/DashboardPage";
import { DevicePage } from "@/pages/DevicePage";
import { HermesPage } from "@/pages/HermesPage";
import { HistoryPage } from "@/pages/HistoryPage";
import { LocalAIPage } from "@/pages/LocalAIPage";
import { LoginPage } from "@/pages/LoginPage";
import { MonitoringPage } from "@/pages/MonitoringPage";
import { NotFoundPage } from "@/pages/NotFoundPage";
import { ProxiesPage } from "@/pages/ProxiesPage";
import { SettingsPage } from "@/pages/SettingsPage";

/**
 * Gate for authenticated routes. Unauthenticated visitors are sent to /login
 * with the attempted path so LoginPage can return them after sign-in.
 * (While the session probe is running, AuthProvider renders the splash.)
 */
function RequireAuth() {
  const { isAuthenticated } = useAuth();
  const location = useLocation();
  if (!isAuthenticated) {
    const attempted = `${location.pathname}${location.search}${location.hash}`;
    const from = attempted.startsWith("/login") || attempted.startsWith("/auth") ? "/" : attempted;
    return <Navigate to="/login" replace state={{ from }} />;
  }
  return <Outlet />;
}

/**
 * `/auth` landing route for launcher tickets. AuthProvider has already
 * exchanged (and stripped) the ticket before routes render; this simply
 * forwards to the dashboard or the sign-in screen.
 */
function AuthGate() {
  const { isAuthenticated } = useAuth();
  return <Navigate to={isAuthenticated ? "/" : "/login"} replace />;
}

function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/auth" element={<AuthGate />} />
      <Route element={<RequireAuth />}>
        <Route element={<AppShell />}>
          <Route path="/" element={<DashboardPage />} />
          <Route path="/accounts" element={<AccountsPage />} />
          <Route path="/proxies" element={<ProxiesPage />} />
          <Route path="/monitoring" element={<MonitoringPage />} />
          <Route path="/local-ai" element={<LocalAIPage />} />
          <Route path="/device" element={<DevicePage />} />
          <Route path="/history" element={<HistoryPage />} />
          <Route path="/hermes" element={<HermesPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Route>
      </Route>
    </Routes>
  );
}

/**
 * Application root: BrowserRouter → AuthProvider → TooltipProvider.
 * Routes: /, /accounts, /proxies, /monitoring, /local-ai, /device,
 * /history, /hermes, /settings, /login, /auth and an authenticated fallback
 * page for unknown paths.
 */
export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <TooltipProvider delayDuration={200} skipDelayDuration={300}>
          <AppRoutes />
          <Toaster
            theme="dark"
            position="bottom-right"
            closeButton
            duration={4000}
            toastOptions={{
              classNames: {
                toast:
                  "!rounded-xl !border !border-white/[0.1] !bg-[#12151d]/95 !font-sans !text-slate-100 !shadow-[0_24px_60px_-16px_rgba(0,0,0,0.9)] !backdrop-blur-xl",
                title: "!text-[13px] !font-medium",
                description: "!text-[12px] !text-slate-400",
                actionButton: "!rounded-md !bg-pink-400 !font-medium !text-slate-950",
                cancelButton: "!rounded-md !bg-white/[0.06] !text-slate-200",
                closeButton: "!border-white/[0.08] !bg-[#12151d] !text-slate-400 hover:!text-slate-100",
              },
            }}
          />
        </TooltipProvider>
      </AuthProvider>
    </BrowserRouter>
  );
}
