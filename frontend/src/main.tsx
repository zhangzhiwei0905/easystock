import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Routes, Route, Navigate } from "react-router-dom";
import { MotionConfig } from "motion/react";
import "./index.css";
import App from "./App.tsx";
import AdminOnlyRoute from "./components/AdminOnlyRoute.tsx";
import StockAnalysis from "./pages/StockAnalysis.tsx";
import { KnowledgeArticle, KnowledgeCatalog } from "./pages/Knowledge.tsx";
import Portfolio from "./pages/Portfolio.tsx";
import { FundsDetail } from "./pages/Funds.tsx";
import Groups from "./pages/Groups.tsx";
import Alerts from "./pages/Alerts.tsx";
import Reports from "./pages/Reports.tsx";
import News from "./pages/News.tsx";
import SectorLeaders from "./pages/SectorLeaders.tsx";
import Admin from "./pages/Admin.tsx";
import AuthCallback from "./pages/AuthCallback.tsx";
import NotFound from "./pages/NotFound.tsx";
import ToastHost from "./components/ToastHost.tsx";
import { ThemeProvider } from "./lib/theme.tsx";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <MotionConfig reducedMotion="user">
      <ThemeProvider>
        <BrowserRouter>
          <ToastHost />
          <Routes>
            <Route path="/" element={<Navigate to="/portfolio" replace />} />
            <Route path="/welcome" element={<Navigate to="/portfolio" replace />} />
            <Route path="/auth/callback" element={<AuthCallback />} />
            <Route path="/admin" element={<Admin />} />
            <Route element={<App />}>
              <Route path="stock" element={<StockAnalysis />} />
            <Route path="stock/:code" element={<StockAnalysis />} />
            <Route path="news" element={<News />} />
            <Route path="limitup" element={<Navigate to="/reports" replace />} />
            <Route
              path="knowledge"
              element={
                <AdminOnlyRoute>
                  <KnowledgeCatalog />
                </AdminOnlyRoute>
              }
            />
            <Route
              path="knowledge/:slug"
              element={
                <AdminOnlyRoute>
                  <KnowledgeArticle />
                </AdminOnlyRoute>
              }
            />
            <Route path="sector" element={<Navigate to="/leaders" replace />} />
            <Route path="leaders" element={<SectorLeaders />} />
            <Route path="portfolio" element={<Portfolio />} />
            <Route path="funds" element={<Navigate to="/portfolio?view=funds" replace />} />
            <Route path="funds/:code" element={<FundsDetail />} />
            <Route path="groups" element={<Groups />} />
            <Route
              path="alerts"
              element={
                <AdminOnlyRoute>
                  <Alerts />
                </AdminOnlyRoute>
              }
            />
            <Route path="reports" element={<Reports />} />
            <Route path="*" element={<NotFound />} />
            </Route>
          </Routes>
        </BrowserRouter>
      </ThemeProvider>
    </MotionConfig>
  </StrictMode>
);
