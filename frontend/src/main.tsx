import React, { useEffect } from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { QueryClient, QueryClientProvider, useQueryClient } from "@tanstack/react-query";
import "./styles.css";
import { ToastProvider, Loading } from "./components/ui";
import { useMe, useSetup } from "./lib/session";
import SetupPage from "./pages/Setup";
import SignInPage from "./pages/SignIn";
import GamesPage from "./pages/Games";
import NewGamePage from "./pages/NewGame";
import GamePage from "./pages/Game";
import FleetPage from "./pages/Fleet";
import ActivityPage from "./pages/Activity";
import SettingsPage from "./pages/Settings";
import PhonesPage from "./pages/Phones";

const qc = new QueryClient({
  defaultOptions: { queries: { refetchOnWindowFocus: false, retry: (n, e: any) => ![401, 403, 404, 409, 503].includes(e?.status) && n < 2 } },
});

function Gate({ children }: { children: React.ReactNode }) {
  const setup = useSetup();
  const me = useMe();
  const loc = useLocation();
  const nav = useNavigate();
  const client = useQueryClient();
  useEffect(() => {
    const out = () => { client.invalidateQueries({ queryKey: ["me"] }); nav("/signin"); };
    window.addEventListener("console:signed-out", out);
    return () => window.removeEventListener("console:signed-out", out);
  }, [client, nav]);
  if (setup.isLoading || me.isLoading) return <Loading what="Starting the console" />;
  const s = setup.data;
  const ready = s?.database?.ok && s?.database?.migrated && s?.database?.environments > 0;
  if (!ready && loc.pathname !== "/setup") return <Navigate to="/setup" replace />;
  if (ready && !me.data?.signed_in && !["/signin", "/setup"].includes(loc.pathname)) return <Navigate to="/signin" replace />;
  return <>{children}</>;
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={qc}>
      <ToastProvider>
        <BrowserRouter>
          <Gate>
            <Routes>
              <Route path="/setup" element={<SetupPage />} />
              <Route path="/signin" element={<SignInPage />} />
              <Route path="/" element={<GamesPage />} />
              <Route path="/games/new" element={<NewGamePage />} />
              <Route path="/games/:slug/*" element={<GamePage />} />
              <Route path="/fleet" element={<FleetPage />} />
              <Route path="/phones" element={<PhonesPage />} />
              <Route path="/activity" element={<ActivityPage />} />
              <Route path="/settings" element={<SettingsPage />} />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </Gate>
        </BrowserRouter>
      </ToastProvider>
    </QueryClientProvider>
  </React.StrictMode>,
);
