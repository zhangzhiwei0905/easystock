import { useCallback, useEffect, useState } from "react";
import { motion } from "motion/react";
import { ArrowClockwise, PencilSimple, Plus, SignOut, Trash } from "@phosphor-icons/react";
import { clearFetchCache, useFetch } from "../lib/useFetch";
import {
  api,
  ApiError,
  AUTH_CHANGE_EVENT,
  authApi,
  clearToken,
  clearUsername,
  getToken,
  getUsername,
} from "../api/client";
import { Card, ErrorBox, Loading } from "../components/ui";
import StockQuoteTable, { type QuoteRow } from "../components/StockQuoteTable";
import StockSearch from "../components/StockSearch";
import { isTradingHours } from "../lib/trading";
import { showToast } from "../lib/toast";
import AuthGate from "./portfolio/AuthGate";

interface GroupInfo {
  id: number;
  name: string;
  is_reserved: number;
  stock_count: number;
}

const REFRESH_MS = 15_000;

export default function Groups() {
  const [authed, setAuthed] = useState(() => Boolean(getToken()));

  useEffect(() => {
    const sync = () => setAuthed(Boolean(getToken()));
    window.addEventListener(AUTH_CHANGE_EVENT, sync);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener(AUTH_CHANGE_EVENT, sync);
      window.removeEventListener("storage", sync);
    };
  }, []);

  if (!authed) {
    return (
      <AuthGate
        title="登录查看自选分组"
        subtitle="自选分组随账号云端同步，多端通用"
        onAuthed={() => setAuthed(true)}
      />
    );
  }
  return <GroupsView onLogout={() => setAuthed(false)} />;
}

function GroupsView({ onLogout }: { onLogout: () => void }) {
  const { data, loading, error, reload } = useFetch<{ groups: GroupInfo[] }>("/api/groups");
  const [activeId, setActiveId] = useState<number | null>(null);
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState("");
  const [err, setErr] = useState("");
  const [refreshTick, setRefreshTick] = useState(0);

  const groupsList = data?.groups || [];
  const active =
    activeId != null && groupsList.some((g) => g.id === activeId)
      ? activeId
      : (groupsList[0]?.id ?? null);

  async function create() {
    const trimmed = newName.trim();
    if (!trimmed) return;
    try {
      const res = await api.post<{ ok: boolean; id: number }>("/api/groups", { name: trimmed });
      setNewName("");
      setCreating(false);
      setErr("");
      await reload();
      setActiveId(res.id);
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "创建失败");
    }
  }

  async function logout() {
    try {
      await authApi.logout();
    } catch {
      /* ignore */
    }
    clearToken();
    clearUsername();
    clearFetchCache();
    showToast("已退出登录", "info");
    onLogout();
  }

  if (loading && !data) return <Loading label="加载分组" />;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-medium tracking-[-0.02em] text-[var(--color-ink)]">自选分组</h1>
          {getUsername() && (
            <p className="mt-1 text-xs text-[var(--color-ink-faint)]">账号 · {getUsername()}</p>
          )}
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => {
              void reload();
              setRefreshTick((n) => n + 1);
            }}
            className="flex min-h-11 items-center gap-1.5 rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] px-4 py-2 text-sm font-medium text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-ink)]/45 hover:text-[var(--color-ink)]"
          >
            <ArrowClockwise size={15} /> 刷新
          </button>
          <button
            type="button"
            onClick={logout}
            className="flex min-h-11 items-center gap-1.5 rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] px-4 py-2 text-sm font-medium text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-ink)]/45 hover:text-[var(--color-ink)]"
          >
            <SignOut size={15} /> 退出
          </button>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        {groupsList.map((g) => {
          const isActive = g.id === active;
          return (
            <button
              key={g.id}
              type="button"
              onClick={() => setActiveId(g.id)}
              className={`relative min-h-10 rounded-full border px-4 py-1.5 text-sm font-medium transition-colors active:scale-[0.98] ${
                isActive
                  ? "border-[var(--color-ink)] text-[var(--color-bg)]"
                  : "border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-soft)] hover:border-[var(--color-ink)]/50 hover:text-[var(--color-ink)]"
              }`}
            >
              {isActive && (
                <motion.span
                  layoutId="groups-active-pill"
                  transition={{ type: "spring", stiffness: 520, damping: 38 }}
                  className="absolute inset-0 rounded-full bg-[var(--color-ink)]"
                />
              )}
              <span className="relative z-10 inline-flex items-center">
                {g.name}
                <span
                  className={`tnum ml-1.5 text-xs ${
                    isActive ? "opacity-75" : "text-[var(--color-ink-faint)]"
                  }`}
                >
                  {g.stock_count}
                </span>
              </span>
            </button>
          );
        })}
        {creating ? (
          <div className="flex flex-wrap items-center gap-1.5">
            <input
              autoFocus
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && create()}
              placeholder="分组名"
              className="min-h-10 w-36 rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] px-3.5 text-base text-[var(--color-ink)] outline-none focus:border-[var(--color-ink)] md:text-sm"
            />
            <button
              type="button"
              onClick={create}
              className="min-h-10 rounded-full bg-[var(--color-ink)] px-4 text-xs font-medium text-[var(--color-bg)] transition-opacity hover:opacity-85 active:scale-[0.98]"
            >
              确定
            </button>
            <button
              type="button"
              onClick={() => {
                setCreating(false);
                setNewName("");
              }}
              className="min-h-10 rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] px-3.5 text-xs font-medium text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-ink)]/50 hover:text-[var(--color-ink)]"
            >
              取消
            </button>
          </div>
        ) : (
          <button
            type="button"
            onClick={() => setCreating(true)}
            className="flex min-h-10 items-center gap-1 rounded-full border border-dashed border-[var(--color-line)] bg-[var(--color-surface)] px-4 py-1.5 text-sm text-[var(--color-ink-faint)] transition-colors hover:border-[var(--color-ink)] hover:text-[var(--color-ink)] active:scale-[0.98]"
          >
            <Plus size={14} weight="bold" /> 新建分组
          </button>
        )}
      </div>

      {(err || error) && <ErrorBox message={err || error || "加载失败"} />}

      {active != null && groupsList.find((g) => g.id === active) && (
        <GroupDetail
          key={active}
          group={groupsList.find((g) => g.id === active)!}
          refreshTick={refreshTick}
          onGroupsChanged={reload}
        />
      )}

      {groupsList.length === 0 && (
        <Card>
          <div className="px-5 py-10 text-center text-sm text-[var(--color-ink-faint)]">
            还没有分组，点击上方"新建分组"创建一个
          </div>
        </Card>
      )}
    </div>
  );
}

function GroupDetail({
  group,
  refreshTick,
  onGroupsChanged,
}: {
  group: GroupInfo;
  refreshTick: number;
  onGroupsChanged: () => void;
}) {
  const { data, loading, reload } = useFetch<{ rows: QuoteRow[] }>(
    `/api/groups/${group.id}/quotes`
  );
  const [renaming, setRenaming] = useState(false);
  const [name, setName] = useState(group.name);
  const [err, setErr] = useState("");
  const [trading, setTrading] = useState(isTradingHours);

  useEffect(() => {
    const tick = window.setInterval(() => setTrading(isTradingHours()), 30_000);
    return () => window.clearInterval(tick);
  }, []);

  const reloadQuotes = useCallback(() => {
    void reload();
  }, [reload]);

  useEffect(() => {
    if (refreshTick > 0) reloadQuotes();
  }, [refreshTick, reloadQuotes]);

  useEffect(() => {
    if (!trading) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") reloadQuotes();
    }, REFRESH_MS);
    const onVisible = () => {
      if (document.visibilityState === "visible") reloadQuotes();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [trading, reloadQuotes]);

  async function rename() {
    const trimmed = name.trim();
    if (!trimmed || trimmed === group.name) {
      setRenaming(false);
      return;
    }
    try {
      await api.put(`/api/groups/${group.id}`, { name: trimmed });
      setRenaming(false);
      setErr("");
      onGroupsChanged();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "改名失败");
    }
  }

  async function del() {
    if (!window.confirm(`确定删除分组「${group.name}」吗？`)) return;
    try {
      await api.del(`/api/groups/${group.id}`);
      onGroupsChanged();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "删除失败");
    }
  }

  async function removeStock(code: string) {
    try {
      await api.del(`/api/groups/${group.id}/stocks/${code}`);
      reload();
      onGroupsChanged();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "移出失败");
    }
  }

  async function addStock(code: string) {
    try {
      await api.post(`/api/groups/${group.id}/stocks`, { code });
      setErr("");
      reload();
      onGroupsChanged();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "添加失败");
    }
  }

  return (
    <Card>
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--color-line-soft)] px-4 py-3.5 sm:px-5 sm:py-4">
        {renaming ? (
          <div className="flex flex-wrap items-center gap-1.5">
            <input
              autoFocus
              value={name}
              onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && rename()}
              className="min-h-10 rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] px-3.5 py-1.5 text-base text-[var(--color-ink)] outline-none focus:border-[var(--color-ink)] md:text-sm"
            />
            <button
              type="button"
              onClick={rename}
              className="min-h-10 rounded-full bg-[var(--color-ink)] px-4 py-1.5 text-xs font-medium text-[var(--color-bg)] transition-opacity hover:opacity-85 active:scale-[0.98]"
            >
              保存
            </button>
            <button
              type="button"
              onClick={() => {
                setRenaming(false);
                setName(group.name);
              }}
              className="min-h-10 rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] px-3.5 py-1.5 text-xs font-medium text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-ink)]/50 hover:text-[var(--color-ink)]"
            >
              取消
            </button>
          </div>
        ) : (
          <div className="flex items-center gap-2">
            <h2 className="text-[15px] font-medium tracking-[-0.01em] text-[var(--color-ink)]">{group.name}</h2>
            <span className="text-xs text-[var(--color-ink-faint)]">
              {trading ? "· 交易中自动刷新" : "· 已收盘"}
            </span>
          </div>
        )}
        {!renaming && (
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setRenaming(true)}
              title="改名"
              aria-label="重命名分组"
              className="flex h-9 w-9 items-center justify-center rounded-full border border-transparent text-[var(--color-ink-faint)] transition-colors hover:border-[var(--color-line)] hover:bg-[var(--color-surface2)] hover:text-[var(--color-ink)]"
            >
              <PencilSimple size={15} />
            </button>
            <button
              type="button"
              onClick={del}
              title="删除分组"
              aria-label="删除分组"
              className="flex h-9 w-9 items-center justify-center rounded-full border border-transparent text-[var(--color-ink-faint)] transition-colors hover:border-[var(--color-up)]/30 hover:bg-[var(--color-up-soft)] hover:text-[var(--color-up)]"
            >
              <Trash size={15} />
            </button>
          </div>
        )}
      </div>
      {err && (
        <div className="px-4 pt-3 sm:px-5">
          <ErrorBox message={err} />
        </div>
      )}
      <div className="border-b border-[var(--color-line-soft)] px-4 py-3.5 sm:px-5 sm:py-4">
        <StockSearch
          onPick={addStock}
          submitLabel="添加"
          clearOnPick
          placeholder="搜索并加入当前分组：代码 / 名称或简写 / 拼音首字母"
        />
      </div>
      {loading && !data ? (
        <Loading label="加载行情" />
      ) : (
        <StockQuoteTable
          rows={data?.rows || []}
          trading={trading}
          emptyLabel="这个分组还没有股票，在上方搜索即可加入"
          renderAction={(row) => (
            <button
              type="button"
              onClick={() => removeStock(row.code)}
              className="min-h-8 rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] px-3 py-1 text-xs font-medium text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-up)]/50 hover:text-[var(--color-up)] active:scale-[0.98]"
            >
              移出
            </button>
          )}
        />
      )}
    </Card>
  );
}
