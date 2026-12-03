import { useCallback, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  ArrowLeft,
  BellRinging,
  Books,
  Eye,
  EyeSlash,
  Moon,
  ShieldCheck,
  SignOut,
  Sun,
} from "@phosphor-icons/react";
import {
  ADMIN_AUTH_CHANGE_EVENT,
  adminApi,
  clearAdminToken,
  getAdminToken,
  getEffectiveAdminToken,
  setAdminToken,
} from "../api/admin";
import { AUTH_CHANGE_EVENT, ApiError } from "../api/client";
import { StockDrawerProvider } from "../components/StockDrawerProvider";
import { Card, Tabs } from "../components/ui";
import { useTheme } from "../lib/theme";
import AdminBarkTab from "./admin/AdminBarkTab";
import AdminLlmTab from "./admin/AdminLlmTab";
import AdminPromptsTab from "./admin/AdminPromptsTab";
import AdminSecurityTab from "./admin/AdminSecurityTab";
import AdminUsersTab from "./admin/AdminUsersTab";

function AdminLoginGate({ onSuccess }: { onSuccess: () => void }) {
  const [password, setPassword] = useState("");
  const [showPw, setShowPw] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!password || busy) return;
    setBusy(true);
    setErr("");
    try {
      const res = await adminApi.login(password);
      setAdminToken(res.token);
      onSuccess();
    } catch (error) {
      setErr(error instanceof ApiError ? error.message : "管理员登录失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid min-h-dvh place-items-center bg-[var(--color-bg)] px-4">
      <Card className="w-full max-w-sm p-6 sm:p-7">
        <div className="mb-5 flex flex-col items-center text-center">
          <div className="mb-3 grid h-12 w-12 place-items-center rounded-lg bg-[var(--color-accent-soft)] text-[var(--color-accent-strong)]">
            <ShieldCheck size={24} weight="bold" />
          </div>
          <h1 className="text-lg font-semibold text-[var(--color-ink)]">EasyStock · 管理后台</h1>
          <p className="mt-1 text-xs text-[var(--color-ink-faint)]">
            仅限管理员访问，与前台普通账号登录态完全隔离
          </p>
        </div>

        <form onSubmit={submit} className="space-y-3">
          <div className="relative">
            <input
              type={showPw ? "text" : "password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="请输入管理员密码"
              autoComplete="current-password"
              className="h-11 w-full rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] pl-3.5 pr-10 text-sm text-[var(--color-ink)] focus:border-[var(--color-accent)] focus:outline-none"
            />
            <button
              type="button"
              aria-label={showPw ? "隐藏密码" : "显示密码"}
              onClick={() => setShowPw((v) => !v)}
              className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded p-1 text-[var(--color-ink-faint)] hover:text-[var(--color-ink)]"
            >
              {showPw ? <EyeSlash size={16} /> : <Eye size={16} />}
            </button>
          </div>

          {err && (
            <p className="rounded-lg border border-[var(--color-up)]/35 bg-[var(--color-up-soft)] px-3 py-2 text-xs text-[var(--color-up)]">
              {err}
            </p>
          )}

          <button
            type="submit"
            disabled={busy || !password}
            className="min-h-11 w-full rounded-lg bg-[var(--color-accent)] text-sm font-medium text-white disabled:cursor-not-allowed disabled:opacity-50"
          >
            {busy ? "验证中..." : "进入管理后台"}
          </button>
        </form>

        <div className="mt-4 text-center">
          <Link to="/portfolio" className="text-xs text-[var(--color-ink-faint)] hover:text-[var(--color-ink)]">
            返回EasyStock前台
          </Link>
        </div>
      </Card>
    </div>
  );
}

const VALID_TABS = new Set(["users", "bark", "llm", "prompts", "security"]);

export default function Admin() {
  const { theme, toggle } = useTheme();
  const [searchParams, setSearchParams] = useSearchParams();
  const [authed, setAuthed] = useState(() => Boolean(getEffectiveAdminToken()));
  const [checking, setChecking] = useState(() => Boolean(getEffectiveAdminToken()));
  const initialTab = VALID_TABS.has(searchParams.get("tab") || "")
    ? (searchParams.get("tab") as string)
    : "users";
  const [tab, setTabState] = useState(initialTab);
  const [refreshSignal, setRefreshSignal] = useState(0);

  function setTab(next: string) {
    setTabState(next);
    const params = new URLSearchParams(searchParams);
    if (next === "users") params.delete("tab");
    else params.set("tab", next);
    setSearchParams(params, { replace: true });
  }

  const verifySession = useCallback(async () => {
    if (!getEffectiveAdminToken()) {
      setAuthed(false);
      setChecking(false);
      return;
    }
    setChecking(true);
    try {
      await adminApi.me();
      setAuthed(true);
    } catch {
      if (getAdminToken()) clearAdminToken();
      setAuthed(false);
    } finally {
      setChecking(false);
    }
  }, []);

  useEffect(() => {
    verifySession();
    function onAuthChange() {
      void verifySession();
    }
    window.addEventListener(ADMIN_AUTH_CHANGE_EVENT, onAuthChange);
    window.addEventListener(AUTH_CHANGE_EVENT, onAuthChange);
    return () => {
      window.removeEventListener(ADMIN_AUTH_CHANGE_EVENT, onAuthChange);
      window.removeEventListener(AUTH_CHANGE_EVENT, onAuthChange);
    };
  }, [verifySession]);

  async function handleLogout() {
    try {
      await adminApi.logout();
    } catch {
      /* 忽略过期会话 */
    } finally {
      clearAdminToken();
      setAuthed(false);
    }
  }

  if (checking) {
    return (
      <div className="grid min-h-dvh place-items-center bg-[var(--color-bg)] text-sm text-[var(--color-ink-soft)]">
        正在校验管理员会话...
      </div>
    );
  }

  if (!authed) {
    return <AdminLoginGate onSuccess={() => setAuthed(true)} />;
  }

  return (
    <StockDrawerProvider>
      <div className="min-h-dvh bg-[var(--color-bg)]">
        <header className="sticky top-0 z-40 border-b border-[var(--color-line)] bg-[var(--color-surface)]/95">
          <div className="mx-auto flex h-16 max-w-[1440px] items-center justify-between gap-4 px-4 sm:px-6 lg:px-8">
            <div className="flex items-center gap-3">
              <div className="grid h-9 w-9 place-items-center rounded-lg bg-[var(--color-accent-soft)] text-[var(--color-accent-strong)]">
                <ShieldCheck size={19} weight="bold" />
              </div>
              <div>
                <h1 className="text-sm font-semibold text-[var(--color-ink)]">EasyStock · 管理后台</h1>
                <p className="hidden text-[11px] text-[var(--color-ink-faint)] sm:block">
                  Bark 推送 · 大模型 · 提示词 · 用户与持仓
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Link
                to="/alerts"
                className="hidden min-h-9 items-center gap-1.5 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 text-xs font-medium text-[var(--color-ink-soft)] hover:text-[var(--color-ink)] sm:inline-flex"
              >
                <BellRinging size={14} />
                <span>盯盘</span>
              </Link>
              <Link
                to="/knowledge"
                className="hidden min-h-9 items-center gap-1.5 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 text-xs font-medium text-[var(--color-ink-soft)] hover:text-[var(--color-ink)] sm:inline-flex"
              >
                <Books size={14} />
                <span>知识库</span>
              </Link>
              <Link
                to="/portfolio"
                className="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 text-xs font-medium text-[var(--color-ink-soft)] hover:text-[var(--color-ink)]"
              >
                <ArrowLeft size={14} />
                <span>返回前台</span>
              </Link>
              <button
                type="button"
                onClick={toggle}
                aria-label="切换主题"
                className="grid h-9 w-9 place-items-center rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] text-[var(--color-ink-soft)] hover:text-[var(--color-ink)]"
              >
                {theme === "dark" ? <Sun size={16} /> : <Moon size={16} />}
              </button>
              <button
                type="button"
                onClick={handleLogout}
                className="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 text-xs font-medium text-[var(--color-ink-soft)] hover:text-[var(--color-up)]"
              >
                <SignOut size={14} />
                <span>退出后台</span>
              </button>
            </div>
          </div>
        </header>

        <main className="mx-auto max-w-[1440px] space-y-5 px-4 py-6 sm:px-6 lg:px-8">
          <Tabs
            label="管理后台导航"
            active={tab}
            onChange={setTab}
            wrap
            tabs={[
              { id: "users", label: "用户与持仓" },
              { id: "bark", label: "Bark 推送" },
              { id: "llm", label: "大模型配置" },
              { id: "prompts", label: "提示词管理" },
              { id: "security", label: "安全设置" },
            ]}
          />

          {tab === "users" && <AdminUsersTab refreshSignal={refreshSignal} />}
          {tab === "bark" && <AdminBarkTab />}
          {tab === "llm" && (
            <AdminLlmTab onUpdated={() => setRefreshSignal((n) => n + 1)} />
          )}
          {tab === "prompts" && <AdminPromptsTab />}
          {tab === "security" && (
            <AdminSecurityTab onUpdated={() => setRefreshSignal((n) => n + 1)} />
          )}
        </main>
      </div>
    </StockDrawerProvider>
  );
}
