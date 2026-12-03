import { useState, useEffect, useCallback, useRef } from "react";
import { useSearchParams } from "react-router-dom";
import {
  Trash,
  ArrowClockwise,
  SignOut,
  PencilSimple,
  TrendUp,
  TrendDown,
  ChartLine,
  X,
  FloppyDisk,
  Eye,
  EyeSlash,
} from "@phosphor-icons/react";
import {
  ACCOUNT_MERGED_EVENT,
  api,
  ApiError,
  AUTH_CHANGE_EVENT,
  getDisplayName,
  getToken,
  clearToken,
  getUsername,
  clearUsername,
  authApi,
} from "../api/client";
import type {
  HoldingRow,
  PortfolioSummary,
  PortfolioReview,
  PortfolioTrade,
  TradeSide,
} from "../api/client";
import { fundApi, type FundListResp } from "../api/fund";
import { Card, CardHead, Loading, EmptyState, Pill, Tabs } from "../components/ui";
import KLineChart from "../components/charts/KLineChart";
import StockLink from "../components/StockLink";
import { fmtNum, fmtPct, fmtSignedNum, fmtMoney, dirColor } from "../lib/format";
import {
  derivePortfolioMovement,
  type MovementSnapshot,
  type MovementState,
} from "../lib/portfolioMovement";
import { isTradingHours } from "../lib/trading";
import { clearFetchCache } from "../lib/useFetch";
import { showToast } from "../lib/toast";
import AuthGate from "./portfolio/AuthGate";
import FundHoldingsSection from "./portfolio/FundHoldingsSection";
import UnifiedAddAsset from "./portfolio/UnifiedAddAsset";

const PRIVACY_KEY = "astock_privacy";
const STOCK_REFRESH_MS = 10_000;
const FUND_REFRESH_MS = 60_000;

type PortfolioViewFilter = "all" | "stocks" | "funds";

function parseViewFilter(raw: string | null): PortfolioViewFilter {
  if (raw === "stocks" || raw === "funds") return raw;
  return "all";
}

function shanghaiDate(): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date());
  const value = Object.fromEntries(parts.map((part) => [part.type, part.value]));
  return `${value.year}-${value.month}-${value.day}`;
}

export default function Portfolio() {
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

  if (!authed) return <AuthGate onAuthed={() => setAuthed(true)} />;
  return <PortfolioView onLogout={() => setAuthed(false)} />;
}

interface QuotesResp {
  rows: HoldingRow[];
  summary: PortfolioSummary;
}

function PortfolioView({ onLogout }: { onLogout: () => void }) {
  const [searchParams, setSearchParams] = useSearchParams();
  const viewFilter = parseViewFilter(searchParams.get("view"));

  const [data, setData] = useState<QuotesResp | null>(null);
  const [fundData, setFundData] = useState<FundListResp | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  const [movements, setMovements] = useState<Map<string, MovementState>>(new Map());
  const [reviewCode, setReviewCode] = useState("");
  const [reviewVersion, setReviewVersion] = useState(0);
  const [trading, setTrading] = useState(isTradingHours);
  const [privacyHidden, setPrivacyHidden] = useState(() => {
    try {
      return localStorage.getItem(PRIVACY_KEY) === "1";
    } catch {
      return false;
    }
  });

  const previousSnapshot = useRef<Map<string, MovementSnapshot>>(new Map());

  const togglePrivacy = useCallback(() => {
    setPrivacyHidden((prev) => {
      const next = !prev;
      try {
        localStorage.setItem(PRIVACY_KEY, next ? "1" : "0");
      } catch {
        /* ignore */
      }
      return next;
    });
  }, []);

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if (e.key.toLowerCase() !== "h" || e.metaKey || e.ctrlKey || e.altKey) return;
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target?.isContentEditable) {
        return;
      }
      togglePrivacy();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [togglePrivacy]);

  useEffect(() => {
    const tick = window.setInterval(() => setTrading(isTradingHours()), 30_000);
    return () => window.clearInterval(tick);
  }, []);

  const loadStocks = useCallback(async () => {
    try {
      const r = await api.get<QuotesResp>("/api/portfolio/quotes");
      const nextMovement = derivePortfolioMovement(
        r.rows.map((row) => ({
          code: row.code,
          price: row.price,
          marketValue: row.market_value,
        })),
        previousSnapshot.current
      );
      previousSnapshot.current = nextMovement.nextSnapshot;
      setMovements(nextMovement.movements);
      setData(r);
      setErr("");
      setUpdatedAt(new Date());
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        clearToken();
        onLogout();
        return;
      }
      setErr(e instanceof ApiError ? e.message : "加载持仓失败");
    }
  }, [onLogout]);

  const loadFunds = useCallback(async () => {
    try {
      const r = await fundApi.list();
      setFundData(r);
      setUpdatedAt(new Date());
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        clearToken();
        onLogout();
      }
    }
  }, [onLogout]);

  const loadAll = useCallback(async () => {
    await Promise.all([loadStocks(), loadFunds()]);
    setLoading(false);
  }, [loadStocks, loadFunds]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  useEffect(() => {
    const onMerged = () => void loadAll();
    window.addEventListener(ACCOUNT_MERGED_EVENT, onMerged);
    return () => window.removeEventListener(ACCOUNT_MERGED_EVENT, onMerged);
  }, [loadAll]);

  useEffect(() => {
    if (!trading) return;
    const stockTimer = window.setInterval(() => {
      if (document.visibilityState === "visible") void loadStocks();
    }, STOCK_REFRESH_MS);
    const fundTimer = window.setInterval(() => {
      if (document.visibilityState === "visible") void loadFunds();
    }, FUND_REFRESH_MS);
    const onVisible = () => {
      if (document.visibilityState === "visible") {
        void loadStocks();
        void loadFunds();
      }
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(stockTimer);
      window.clearInterval(fundTimer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [trading, loadStocks, loadFunds]);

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

  function changed(code?: string) {
    void loadStocks();
    if (code) setReviewCode(code);
    setReviewVersion((v) => v + 1);
  }

  function setView(next: PortfolioViewFilter) {
    const params = new URLSearchParams(searchParams);
    if (next === "all") params.delete("view");
    else params.set("view", next);
    setSearchParams(params, { replace: true });
  }

  if (loading && !data && !fundData) return <Loading label="加载持仓" />;

  const stockRows = data?.rows || [];
  const s = data?.summary;
  const fundRows = fundData?.rows || [];
  const fs = fundData?.summary;

  const stockMv = s?.market_value ?? 0;
  const fundAmountTotal = fundRows.reduce((acc, r) => acc + (r.amount || 0), 0);
  const totalAssets = stockMv + fundAmountTotal;

  const stockToday = s?.today_pnl ?? 0;
  const fundToday = (fs?.today_pnl ?? 0) + (fs?.estimated_pnl ?? 0);
  const combinedToday = stockToday + fundToday;
  const combinedTodayPct = totalAssets > 0 ? (combinedToday / totalAssets) * 100 : 0;
  const totalFloatPnl = s?.pnl ?? 0;
  const totalFloatPct = s?.pnl_pct ?? 0;
  const upCount = stockRows.filter((r) => r.change_pct > 0).length;
  const downCount = stockRows.filter((r) => r.change_pct < 0).length;

  const showStocks = viewFilter === "all" || viewFilter === "stocks";
  const showFunds = viewFilter === "all" || viewFilter === "funds";
  const accountLabel = getDisplayName() || getUsername();

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-medium tracking-[-0.02em] text-[var(--color-ink)]">我的持仓</h1>
          <div className="mt-1.5 flex flex-wrap items-center gap-2 text-xs text-[var(--color-ink-faint)]">
            <span
              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 font-medium ${
                trading
                  ? "border-[var(--color-up)]/30 bg-[var(--color-up-soft)] text-[var(--color-up)]"
                  : "border-[var(--color-line)] bg-[var(--color-surface2)] text-[var(--color-ink-faint)]"
              }`}
            >
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  trading ? "bg-[var(--color-up)]" : "bg-[var(--color-ink-faint)]"
                }`}
              />
              {trading ? "交易中" : "已收盘"}
            </span>
            {updatedAt && <span className="tnum">更新 {updatedAt.toLocaleTimeString("zh-CN")}</span>}
            {accountLabel && <span>· {accountLabel}</span>}
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={togglePrivacy}
            title={privacyHidden ? "显示金额（快捷键 H）" : "隐藏金额（快捷键 H）"}
            aria-pressed={privacyHidden}
            className={`flex min-h-11 items-center gap-1.5 rounded-full border px-4 py-2 text-sm font-medium transition-colors active:scale-[0.98] ${
              privacyHidden
                ? "border-[var(--color-ink)] bg-[var(--color-ink)] text-[var(--color-bg)]"
                : "border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-soft)] hover:border-[var(--color-ink)]/45 hover:text-[var(--color-ink)]"
            }`}
          >
            {privacyHidden ? <Eye size={16} /> : <EyeSlash size={16} />}
            <span className="hidden sm:inline">{privacyHidden ? "显示金额" : "隐藏金额"}</span>
          </button>
          <button
            type="button"
            onClick={() => void loadAll()}
            className="flex min-h-11 items-center gap-1.5 rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] px-4 py-2 text-sm font-medium text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-ink)]/45 hover:text-[var(--color-ink)] active:scale-[0.98]"
          >
            <ArrowClockwise size={15} /> 刷新
          </button>
          <button
            type="button"
            onClick={logout}
            className="flex min-h-11 items-center gap-1.5 rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] px-4 py-2 text-sm font-medium text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-ink)]/45 hover:text-[var(--color-ink)] active:scale-[0.98]"
          >
            <SignOut size={15} /> 退出
          </button>
        </div>
      </div>

      <UnifiedAddAsset
        existingCodes={stockRows.filter((r) => r.shares > 0).map((r) => r.code)}
        existingHoldings={stockRows
          .filter((r) => r.shares > 0)
          .map((r) => ({ code: r.code, name: r.name, cost: r.cost, shares: r.shares }))}
        onAdded={(kind) => {
          if (kind === "otc_fund") void loadFunds();
          else void loadStocks();
        }}
      />

      {/* 个人持仓核心概览（与全站顶部大盘彻底隔离） */}
      <section aria-label="个人持仓概览" className="space-y-3">
        <div className="flex flex-wrap items-baseline justify-between gap-2 px-0.5">
          <h2 className="text-sm font-semibold text-[var(--color-ink)]">个人持仓概览</h2>
          <span className="tnum text-xs text-[var(--color-ink-faint)]">
            {privacyHidden
              ? "金额已隐私遮罩"
              : fundRows.length > 0
                ? `总净资产 ${fmtMoney(totalAssets)}（股 ${fmtMoney(stockMv)} / 基 ${fmtMoney(fundAmountTotal)}）`
                : `共 ${stockRows.length} 只持仓`}
          </span>
        </div>

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          {/* 左侧焦点主卡：今日合计收益 + 总资产规模 */}
          <Card className="lg:col-span-7">
            <div className="grid h-full grid-cols-1 divide-y divide-[var(--color-line-soft)] sm:grid-cols-2 sm:divide-x sm:divide-y-0">
              <div
                className={`border-l-4 px-5 py-5 transition-colors ${
                  !privacyHidden && combinedToday !== 0
                    ? combinedToday > 0
                      ? "border-l-[var(--color-up)] bg-[var(--color-up-soft)]/35"
                      : "border-l-[var(--color-down)] bg-[var(--color-down-soft)]/35"
                    : "border-l-[var(--color-line)]"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-medium text-[var(--color-ink-soft)]">今日合计收益</span>
                  <span
                    className={`tnum rounded-full px-2.5 py-0.5 text-xs font-bold ${
                      combinedToday > 0
                        ? "bg-[var(--color-up)]/15 text-[var(--color-up)]"
                        : combinedToday < 0
                          ? "bg-[var(--color-down)]/15 text-[var(--color-down)]"
                          : "bg-[var(--color-surface2)] text-[var(--color-flat)]"
                    }`}
                  >
                    {fmtPct(combinedTodayPct)}
                  </span>
                </div>
                <div
                  className={`tnum mt-3 text-3xl font-bold leading-none tracking-tight sm:text-[34px] ${
                    privacyHidden ? "text-[var(--color-ink-soft)]" : dirColor(combinedToday)
                  }`}
                >
                  {privacyHidden ? "****" : fmtSignedNum(combinedToday)}
                </div>
                <div className="tnum mt-2.5 text-xs text-[var(--color-ink-faint)]">
                  {privacyHidden
                    ? "盘中实时估算已遮罩"
                    : fundRows.length > 0
                      ? `股票 ${fmtSignedNum(stockToday)} / 基金 ${fmtSignedNum(fundToday)}`
                      : "按昨收与当日买入成本动态计算"}
                </div>
              </div>

              <div className="flex flex-col justify-between px-5 py-5">
                <div className="text-xs font-medium text-[var(--color-ink-soft)]">总资产规模</div>
                <div className="tnum mt-3 text-2xl font-bold leading-none tracking-tight text-[var(--color-ink)] sm:text-3xl">
                  {privacyHidden ? "****" : fmtMoney(totalAssets)}
                </div>
                <div className="tnum mt-2.5 text-xs text-[var(--color-ink-faint)]">
                  {privacyHidden
                    ? "按快捷键 H 恢复显示"
                    : fundRows.length > 0
                      ? `股 ${fmtMoney(stockMv)} · 基 ${fmtMoney(fundAmountTotal)}`
                      : `${stockRows.length} 只股票 / 场内 ETF`}
                </div>
              </div>
            </div>
          </Card>

          {/* 右侧伴随指标卡：累计浮动盈亏 + 持仓涨跌分布 */}
          <Card className="lg:col-span-5">
            <div className="grid h-full grid-cols-2 divide-x divide-[var(--color-line-soft)]">
              <div className="flex flex-col justify-between px-4 py-5 sm:px-5">
                <div className="flex items-center justify-between gap-1.5">
                  <span className="text-xs font-medium text-[var(--color-ink-soft)]">累计浮动盈亏</span>
                  <span
                    className={`tnum rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                      totalFloatPnl > 0
                        ? "bg-[var(--color-up)]/12 text-[var(--color-up)]"
                        : totalFloatPnl < 0
                          ? "bg-[var(--color-down)]/12 text-[var(--color-down)]"
                          : "bg-[var(--color-surface2)] text-[var(--color-flat)]"
                    }`}
                  >
                    {fmtPct(totalFloatPct)}
                  </span>
                </div>
                <div
                  className={`tnum mt-3 text-xl font-bold leading-none tracking-tight sm:text-2xl ${
                    privacyHidden ? "text-[var(--color-ink-soft)]" : dirColor(totalFloatPnl)
                  }`}
                >
                  {privacyHidden ? "****" : fmtSignedNum(totalFloatPnl)}
                </div>
                <div className="tnum mt-2.5 text-xs text-[var(--color-ink-faint)]">
                  {privacyHidden ? "浮盈数据已隐藏" : `已实现 ${fmtSignedNum(s?.realized_pnl || 0)}`}
                </div>
              </div>

              <div className="flex flex-col justify-between px-4 py-5 sm:px-5">
                <div className="text-xs font-medium text-[var(--color-ink-soft)]">持仓涨跌分布</div>
                <div className="tnum mt-3 text-xl font-bold leading-none tracking-tight text-[var(--color-ink)] sm:text-2xl">
                  {fundRows.length > 0
                    ? `${stockRows.length} 股 · ${fundRows.length} 基`
                    : `${stockRows.length} 只`}
                </div>
                <div className="tnum mt-2.5 flex flex-wrap items-center gap-1.5 text-xs font-semibold">
                  <span className="text-[var(--color-up)]">{upCount} 涨</span>
                  <span className="text-[var(--color-ink-faint)]">·</span>
                  <span className="text-[var(--color-down)]">{downCount} 跌</span>
                  {stockRows.length - upCount - downCount > 0 && (
                    <>
                      <span className="text-[var(--color-ink-faint)]">·</span>
                      <span className="text-[var(--color-flat)]">
                        {stockRows.length - upCount - downCount} 平
                      </span>
                    </>
                  )}
                </div>
              </div>
            </div>
          </Card>
        </div>
      </section>

      {err && <p className="text-sm text-[var(--color-up)]">{err}</p>}

      <Tabs
        label="持仓分类"
        active={viewFilter}
        onChange={(id) => setView(id as PortfolioViewFilter)}
        wrap
        tabs={[
          { id: "all", label: `全部 (${stockRows.length + fundRows.length})` },
          { id: "stocks", label: `股票 / 场内ETF (${stockRows.length})` },
          { id: "funds", label: `场外基金 (${fundRows.length})` },
        ]}
      />

      {showStocks && (
        <Card>
          <CardHead title="股票与场内 ETF" desc={`${stockRows.length} 只`} />
          {stockRows.length === 0 ? (
            <EmptyState label="还没有股票或场内 ETF 持仓，可在上方搜索添加" />
          ) : (
            <HoldingsTable
              rows={stockRows}
              movements={movements}
              privacyHidden={privacyHidden}
              onChanged={changed}
              onReview={setReviewCode}
            />
          )}
        </Card>
      )}

      {reviewCode && (
        <ReviewPanel
          key={`${reviewCode}-${reviewVersion}`}
          code={reviewCode}
          onClose={() => setReviewCode("")}
        />
      )}

      {showFunds && (fundRows.length > 0 || viewFilter === "funds") && (
        <FundHoldingsSection
          rows={fundRows}
          privacyHidden={privacyHidden}
          onChanged={() => void loadFunds()}
        />
      )}
    </div>
  );
}

type ActiveAction = { id: number; mode: "edit" | TradeSide } | null;

function HoldingsTable({
  rows,
  movements,
  privacyHidden,
  onChanged,
  onReview,
}: {
  rows: HoldingRow[];
  movements: Map<string, MovementState>;
  privacyHidden: boolean;
  onChanged: (code?: string) => void;
  onReview: (code: string) => void;
}) {
  const [active, setActive] = useState<ActiveAction>(null);

  async function del(id: number) {
    await api.del(`/api/portfolio/holdings/${id}`);
    onChanged();
  }

  function toggle(id: number, mode: "edit" | TradeSide) {
    setActive((cur) => (cur?.id === id && cur.mode === mode ? null : { id, mode }));
  }

  return (
    <>
      <div className="hidden overflow-x-auto border-t border-[var(--color-line-soft)] md:block">
        <table className="w-full text-sm">
          <thead>
            <tr className="bg-[var(--color-surface2)]/55 text-[11px] font-medium text-[var(--color-ink-faint)]">
              {[
                "名称",
                "现价",
                "涨跌",
                "今日盈亏",
                "成本",
                "持仓/可卖",
                "市值",
                "浮动盈亏",
                "已实现",
                "盈亏%",
                "操作",
              ].map((h, i) => (
                <th
                  key={h + i}
                  className={`px-4 py-2.5 font-normal ${i === 0 ? "text-left" : "text-right"}`}
                >
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <RowGroup
                key={r.id}
                row={r}
                movement={movements.get(r.code)}
                privacyHidden={privacyHidden}
                active={active?.id === r.id ? active.mode : null}
                onToggle={(mode) => toggle(r.id, mode)}
                onDelete={() => del(r.id)}
                onReview={() => onReview(r.code)}
                onChanged={(code) => {
                  setActive(null);
                  onChanged(code);
                }}
              />
            ))}
          </tbody>
        </table>
      </div>
      <div className="space-y-2 border-t border-[var(--color-line-soft)] p-2.5 md:hidden">
        {rows.map((h) => (
          <HoldingCard
            key={h.id}
            row={h}
            movement={movements.get(h.code)}
            privacyHidden={privacyHidden}
            active={active?.id === h.id ? active.mode : null}
            onToggle={(mode) => toggle(h.id, mode)}
            onDelete={() => del(h.id)}
            onReview={() => onReview(h.code)}
            onChanged={(code) => {
              setActive(null);
              onChanged(code);
            }}
          />
        ))}
      </div>
    </>
  );
}

function HoldingCard({
  row,
  movement,
  privacyHidden,
  active,
  onToggle,
  onDelete,
  onReview,
  onChanged,
}: {
  row: HoldingRow;
  movement?: MovementState;
  privacyHidden: boolean;
  active: "edit" | TradeSide | null;
  onToggle: (mode: "edit" | TradeSide) => void;
  onDelete: () => void;
  onReview: () => void;
  onChanged: (code?: string) => void;
}) {
  const cardBorderTone =
    row.change_pct > 0
      ? "border-l-[var(--color-up)]"
      : row.change_pct < 0
        ? "border-l-[var(--color-down)]"
        : "border-l-[var(--color-line)]";

  return (
    <div className={`rounded-lg border border-l-2 border-[var(--color-line-soft)] bg-[var(--color-surface)] p-3 ${cardBorderTone}`}>
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <StockLink code={row.code} name={row.name} className="block">
            <div className="truncate text-[15px] font-semibold text-[var(--color-ink)]">{row.name}</div>
            <div className="tnum text-xs text-[var(--color-ink-faint)]">{row.code}</div>
          </StockLink>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          <ActionButton title="编辑成本" onClick={() => onToggle("edit")}>
            <PencilSimple size={15} />
          </ActionButton>
          <ActionButton title="买入" tone="up" onClick={() => onToggle("buy")}>
            <TrendUp size={15} />
          </ActionButton>
          <ActionButton title="卖出" tone="down" onClick={() => onToggle("sell")}>
            <TrendDown size={15} />
          </ActionButton>
          <ActionButton title="复盘" onClick={onReview}>
            <ChartLine size={15} />
          </ActionButton>
          <ActionButton title="删除" tone="danger" onClick={onDelete}>
            <Trash size={15} />
          </ActionButton>
        </div>
      </div>
      <div className="mt-2.5 grid grid-cols-2 gap-2 text-xs">
        <div>
          <span className="text-[var(--color-ink-faint)]">现价</span>
          <div className={`tnum text-sm font-bold ${dirColor(row.change_pct)}`}>
            {fmtNum(row.price)}
            <span className="ml-1 font-semibold">{fmtPct(row.change_pct)}</span>
          </div>
          <MovementBadge movement={movement} compact />
        </div>
        <div className="text-right">
          <span className="text-[var(--color-ink-faint)]">今日盈亏</span>
          <div
            className={`tnum text-sm font-bold ${
              privacyHidden ? "text-[var(--color-ink-faint)]" : dirColor(row.today_pnl)
            }`}
          >
            {privacyHidden ? "****" : fmtSignedNum(row.today_pnl)}
          </div>
        </div>
        <div>
          <span className="text-[var(--color-ink-faint)]">成本/数量</span>
          <div className="tnum text-[var(--color-ink-soft)]">
            {privacyHidden ? "**** / ****" : `${fmtNum(row.cost, 4)} / ${fmtNum(row.shares, 0)}`}
          </div>
          {!privacyHidden && (
            <div className="tnum mt-0.5 text-[10px] text-[var(--color-ink-faint)]">
              可卖 {fmtNum(row.sellable_shares ?? row.shares, 0)}
              {(row.locked_shares ?? 0) > 0 && (
                <span className="text-[var(--color-gold)]">
                  {" "}
                  · T+1 锁定 {fmtNum(row.locked_shares, 0)}
                </span>
              )}
            </div>
          )}
        </div>
        <div className="text-right">
          <span className="text-[var(--color-ink-faint)]">浮动盈亏</span>
          <div className={`tnum text-sm font-bold ${dirColor(row.pnl)}`}>
            {privacyHidden ? `****（${fmtPct(row.pnl_pct)}）` : `${fmtSignedNum(row.pnl)}（${fmtPct(row.pnl_pct)}）`}
          </div>
        </div>
        <div>
          <span className="text-[var(--color-ink-faint)]">市值</span>
          <div className="tnum text-[var(--color-ink-soft)]">
            {privacyHidden ? "****" : fmtMoney(row.market_value)}
          </div>
        </div>
        <div className="text-right">
          <span className="text-[var(--color-ink-faint)]">已实现</span>
          <div
            className={`tnum ${
              privacyHidden ? "text-[var(--color-ink-faint)]" : dirColor(row.realized_pnl || 0)
            }`}
          >
            {privacyHidden ? "****" : fmtSignedNum(row.realized_pnl || 0)}
          </div>
        </div>
      </div>
      {active && (
        <div className="mt-3 border-t border-[var(--color-line-soft)] pt-3">
          {active === "edit" ? (
            <EditHoldingForm row={row} onDone={() => onChanged()} />
          ) : (
            <TradeForm row={row} side={active} onDone={() => onChanged(row.code)} />
          )}
        </div>
      )}
    </div>
  );
}

function RowGroup({
  row,
  movement,
  privacyHidden,
  active,
  onToggle,
  onDelete,
  onReview,
  onChanged,
}: {
  row: HoldingRow;
  movement?: MovementState;
  privacyHidden: boolean;
  active: "edit" | TradeSide | null;
  onToggle: (mode: "edit" | TradeSide) => void;
  onDelete: () => void;
  onReview: () => void;
  onChanged: (code?: string) => void;
}) {
  return (
    <>
      <tr className="border-t border-[var(--color-line-soft)] transition-colors hover:bg-[var(--color-surface2)]/70">
        <td className="px-4 py-3 text-left">
          <StockLink code={row.code} name={row.name} className="hover:text-[var(--color-accent-strong)]">
            <div className="text-[15px] font-semibold text-[var(--color-ink)]">{row.name}</div>
            <div className="tnum text-xs text-[var(--color-ink-faint)]">{row.code}</div>
          </StockLink>
          {!!row.trade_count && (
            <div className="mt-1 text-xs text-[var(--color-ink-faint)]">
              {row.trade_count} 笔记录 · 最近 {row.last_trade_side === "buy" ? "买入" : "卖出"}{" "}
              {row.last_trade_date}
            </div>
          )}
        </td>
        <td className="px-4 py-3 text-right">
          <div className="tnum font-semibold text-[var(--color-ink)]">{fmtNum(row.price)}</div>
          <MovementBadge movement={movement} />
        </td>
        <td className="px-4 py-3 text-right">
          <span
            className={`tnum inline-block rounded-full px-2 py-0.5 text-xs font-semibold ${
              row.change_pct > 0
                ? "bg-[var(--color-up)]/12 text-[var(--color-up)]"
                : row.change_pct < 0
                  ? "bg-[var(--color-down)]/12 text-[var(--color-down)]"
                  : "bg-[var(--color-surface2)] text-[var(--color-flat)]"
            }`}
          >
            {fmtPct(row.change_pct)}
          </span>
        </td>
        <td
          className={`tnum px-4 py-3 text-right text-[15px] font-semibold ${
            privacyHidden ? "text-[var(--color-ink-faint)]" : dirColor(row.today_pnl)
          }`}
        >
          {privacyHidden ? "****" : fmtSignedNum(row.today_pnl)}
        </td>
        <td className="tnum px-4 py-3 text-right text-[var(--color-ink-soft)]">
          {privacyHidden ? "****" : fmtNum(row.cost, 4)}
        </td>
        <td className="tnum px-4 py-3 text-right text-[var(--color-ink-soft)]">
          {privacyHidden ? (
            "****"
          ) : (
            <>
              <div>{fmtNum(row.shares, 0)}</div>
              <div className="mt-0.5 text-[10px] text-[var(--color-ink-faint)]">
                可卖 {fmtNum(row.sellable_shares ?? row.shares, 0)}
              </div>
              {(row.locked_shares ?? 0) > 0 && (
                <div className="mt-0.5 text-[10px] text-[var(--color-gold)]">
                  T+1 锁 {fmtNum(row.locked_shares, 0)}
                </div>
              )}
            </>
          )}
        </td>
        <td className="tnum px-4 py-3 text-right font-semibold text-[var(--color-ink)]">
          {privacyHidden ? "****" : fmtMoney(row.market_value)}
        </td>
        <td
          className={`tnum px-4 py-3 text-right text-[15px] font-semibold ${
            privacyHidden ? "text-[var(--color-ink-faint)]" : dirColor(row.pnl)
          }`}
        >
          {privacyHidden ? "****" : fmtSignedNum(row.pnl)}
        </td>
        <td
          className={`tnum px-4 py-3 text-right ${
            privacyHidden ? "text-[var(--color-ink-faint)]" : dirColor(row.realized_pnl || 0)
          }`}
        >
          {privacyHidden ? "****" : fmtSignedNum(row.realized_pnl || 0)}
        </td>
        <td className={`tnum px-4 py-3 text-right font-semibold ${dirColor(row.pnl_pct)}`}>
          {fmtPct(row.pnl_pct)}
        </td>
        <td className="px-3 py-3 text-right">
          <div className="flex justify-end gap-1.5">
            <ActionButton title="编辑成本" onClick={() => onToggle("edit")}>
              <PencilSimple size={15} />
            </ActionButton>
            <ActionButton title="记录买入" tone="up" onClick={() => onToggle("buy")}>
              <TrendUp size={15} />
            </ActionButton>
            <ActionButton title="记录卖出" tone="down" onClick={() => onToggle("sell")}>
              <TrendDown size={15} />
            </ActionButton>
            <ActionButton title="复盘" onClick={onReview}>
              <ChartLine size={15} />
            </ActionButton>
            <ActionButton title="删除" tone="danger" onClick={onDelete}>
              <Trash size={15} />
            </ActionButton>
          </div>
        </td>
      </tr>
      {active && (
        <tr className="border-t border-[var(--color-line-soft)] bg-[linear-gradient(180deg,var(--color-surface2),var(--color-surface))]">
          <td colSpan={11} className="px-4 py-4">
            {active === "edit" ? (
              <EditHoldingForm row={row} onDone={() => onChanged()} />
            ) : (
              <TradeForm row={row} side={active} onDone={() => onChanged(row.code)} />
            )}
          </td>
        </tr>
      )}
    </>
  );
}

function ActionButton({
  children,
  title,
  tone = "default",
  onClick,
}: {
  children: React.ReactNode;
  title: string;
  tone?: "default" | "up" | "down" | "danger";
  onClick: () => void;
}) {
  const toneCls = {
    default:
      "border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-faint)] hover:border-[var(--color-accent)]/45 hover:text-[var(--color-accent-strong)]",
    up: "border-[var(--color-up)]/20 bg-[var(--color-up-soft)]/55 text-[var(--color-up)] hover:border-[var(--color-up)]/45",
    down: "border-[var(--color-down)]/20 bg-[var(--color-down-soft)]/55 text-[var(--color-down)] hover:border-[var(--color-down)]/45",
    danger:
      "border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-faint)] hover:border-[var(--color-up)]/45 hover:text-[var(--color-up)]",
  }[tone];
  return (
    <button
      type="button"
      onClick={onClick}
      title={title}
      aria-label={title}
      className={`grid h-9 w-9 place-items-center rounded-lg border shadow-[inset_0_1px_0_rgba(255,255,255,0.035)] transition-all hover:-translate-y-0.5 active:translate-y-0 md:h-8 md:w-8 ${toneCls}`}
    >
      {children}
    </button>
  );
}

function MovementBadge({
  movement,
  compact = false,
}: {
  movement?: MovementState;
  compact?: boolean;
}) {
  if (!movement) return null;

  const isUp = movement.direction === "up";
  const isDown = movement.direction === "down";
  const tone = isUp
    ? "border-[var(--color-up)]/35 bg-[var(--color-up-soft)]/55 text-[var(--color-up)]"
    : isDown
      ? "border-[var(--color-down)]/35 bg-[var(--color-down-soft)]/55 text-[var(--color-down)]"
      : "border-[var(--color-line)] bg-[var(--color-surface2)] text-[var(--color-ink-faint)]";
  const deltaLabel = fmtNum(Math.abs(movement.priceDelta));
  const label = !movement.hasPrevious
    ? "待比较"
    : isUp
      ? `+${deltaLabel}`
      : isDown
        ? `-${deltaLabel}`
        : "持平";
  const strength = Math.min(movement.streak, 4);
  const icon = isUp ? <TrendUp size={12} /> : isDown ? <TrendDown size={12} /> : <ChartLine size={12} />;

  return (
    <span
      className={`mt-1 inline-flex items-center justify-end gap-1 rounded-full border px-2 py-0.5 text-[10px] font-medium ${tone} ${
        strength >= 3 ? "shadow-[0_0_0_1px_currentColor]" : ""
      } ${compact ? "" : "float-right"}`}
      title={
        movement.hasPrevious
          ? `较上次刷新：价格 ${fmtSignedNum(movement.priceDelta)}，市值 ${fmtSignedNum(
              movement.marketValueDelta
            )}`
          : "首次刷新后开始比较"
      }
    >
      {icon}
      <span className="tnum">{label}</span>
      {strength > 1 && <span className="tnum opacity-80">x{strength}</span>}
    </span>
  );
}

function EditHoldingForm({ row, onDone }: { row: HoldingRow; onDone: () => void }) {
  const [cost, setCost] = useState(String(row.cost));
  const [shares, setShares] = useState(String(row.shares));
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr("");
    try {
      await api.put(`/api/portfolio/holdings/${row.id}`, {
        cost: parseFloat(cost),
        shares: parseFloat(shares),
      });
      onDone();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "保存失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      onSubmit={submit}
      className="flex flex-wrap items-end gap-3 rounded-lg border border-[var(--color-line-soft)] bg-[var(--color-surface)] p-3"
    >
      <Pill tone="gold">修正持仓</Pill>
      <Field label="成本价">
        <input
          value={cost}
          onChange={(e) => setCost(e.target.value)}
          inputMode="decimal"
          className={`${inputCls} tnum w-32`}
        />
      </Field>
      <Field label="数量(股)">
        <input
          value={shares}
          onChange={(e) => setShares(e.target.value)}
          inputMode="decimal"
          className={`${inputCls} tnum w-28`}
        />
      </Field>
      <button type="submit" disabled={busy} className={primaryBtnCls}>
        <FloppyDisk size={15} /> {busy ? "保存中" : "保存"}
      </button>
      {err && <span className="text-sm text-[var(--color-up)]">{err}</span>}
    </form>
  );
}

function TradeForm({
  row,
  side,
  onDone,
}: {
  row: HoldingRow;
  side: TradeSide;
  onDone: () => void;
}) {
  const [price, setPrice] = useState(row.price ? String(row.price) : "");
  const [shares, setShares] = useState("");
  const [date, setDate] = useState(shanghaiDate);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const label = side === "buy" ? "买入" : "卖出";
  const numericPrice = Number.parseFloat(price) || 0;
  const numericShares = Number.parseFloat(shares) || 0;
  const amount = numericPrice * numericShares;
  const postShares =
    side === "buy" ? row.shares + numericShares : Math.max(row.shares - numericShares, 0);
  const estimatedBuyCost =
    side === "buy" && postShares > 0 ? (row.cost * row.shares + amount) / postShares : 0;
  const estimatedRealized =
    side === "sell" && numericShares > 0 ? (numericPrice - row.cost) * numericShares : 0;
  const checkingToday = date === shanghaiDate();
  const sellableToday = row.sellable_shares ?? row.shares;
  const lockedToday = row.locked_shares ?? 0;
  const sellableForDate = checkingToday ? sellableToday : row.shares;
  const sellTooMuch = side === "sell" && numericShares > sellableForDate;
  const sellBlocked =
    side === "sell" && checkingToday && sellableToday <= 0 && lockedToday > 0;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr("");
    try {
      await api.post("/api/portfolio/trades", {
        code: row.code,
        side,
        price: parseFloat(price),
        shares: parseFloat(shares),
        trade_date: date,
        note,
      });
      onDone();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : `${label}失败`);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      onSubmit={submit}
      className={`rounded-lg border p-3 ${
        side === "buy"
          ? "border-[var(--color-up)]/25 bg-[var(--color-up-soft)]"
          : "border-[var(--color-down)]/25 bg-[var(--color-down-soft)]"
      }`}
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-center gap-3">
          <span
            className={`grid h-10 w-10 place-items-center rounded-lg border ${
              side === "buy"
                ? "border-[var(--color-up)]/35 bg-[var(--color-up-soft)] text-[var(--color-up)]"
                : "border-[var(--color-down)]/35 bg-[var(--color-down-soft)] text-[var(--color-down)]"
            }`}
          >
            {side === "buy" ? <TrendUp size={18} weight="bold" /> : <TrendDown size={18} weight="bold" />}
          </span>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <Pill tone={side === "buy" ? "up" : "down"}>{label}票据</Pill>
              <span className="text-sm font-semibold text-[var(--color-ink)]">{row.name}</span>
              <span className="tnum text-xs text-[var(--color-ink-faint)]">{row.code}</span>
            </div>
            <div className="tnum mt-1 text-xs text-[var(--color-ink-faint)]">
              现价 {fmtNum(row.price)} · 持仓 {fmtNum(row.shares, 0)} 股 · 可卖{" "}
              {fmtNum(sellableToday, 0)} 股 · 成本 {fmtNum(row.cost, 4)}
            </div>
          </div>
        </div>
        <button
          type="button"
          onClick={() => setPrice(row.price ? String(row.price) : "")}
          className="min-h-9 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] px-3 py-1.5 text-xs text-[var(--color-ink-soft)] hover:border-[var(--color-accent)]/50 hover:text-[var(--color-ink)]"
        >
          用现价
        </button>
      </div>

      <div className="mt-3 flex flex-wrap items-end gap-3">
        <Field label="成交价">
          <input
            value={price}
            onChange={(e) => setPrice(e.target.value)}
            inputMode="decimal"
            className={`${inputCls} tnum w-28`}
          />
        </Field>
        <Field label="数量(股)">
          <input
            value={shares}
            onChange={(e) => setShares(e.target.value)}
            inputMode="decimal"
            className={`${inputCls} tnum w-28`}
          />
        </Field>
        <div className="flex flex-wrap gap-1.5 pb-0.5">
          {[100, 500, 1000].map((n) => (
            <button
              key={n}
              type="button"
              onClick={() => setShares(String(n))}
              className="min-h-9 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] px-3 py-1.5 text-xs text-[var(--color-ink-soft)] hover:border-[var(--color-accent)]/50 hover:text-[var(--color-ink)]"
            >
              {n}
            </button>
          ))}
          {side === "sell" && (
            <button
              type="button"
              onClick={() => setShares(String(sellableForDate))}
              disabled={sellableForDate <= 0}
              className="min-h-9 rounded-lg border border-[var(--color-down)]/30 bg-[var(--color-down-soft)]/60 px-3 py-1.5 text-xs text-[var(--color-down)] disabled:cursor-not-allowed disabled:opacity-45"
            >
              全部可卖
            </button>
          )}
        </div>
        <Field label="日期">
          <input
            type="date"
            value={date}
            onChange={(e) => setDate(e.target.value)}
            className={`${inputCls} tnum w-36`}
          />
        </Field>
        <Field label="备注">
          <input
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder="如同花顺同步"
            className={`${inputCls} w-full sm:w-48`}
          />
        </Field>
      </div>

      {side === "sell" && checkingToday && lockedToday > 0 && (
        <p
          className={`mt-3 text-xs ${
            sellableToday > 0 ? "text-[var(--color-gold)]" : "text-[var(--color-up)]"
          }`}
        >
          今日买入 {fmtNum(lockedToday, 0)} 股为 T+1 锁定；当前可卖{" "}
          {fmtNum(sellableToday, 0)} 股。
        </p>
      )}

      <div className="mt-3 grid gap-2 sm:grid-cols-3">
        <TradePreview label="成交金额" value={fmtMoney(amount)} />
        <TradePreview label="交易后数量" value={`${fmtNum(postShares, 0)} 股`} />
        <TradePreview
          label={side === "buy" ? "买后均价参考" : "卖出预估盈亏"}
          value={side === "buy" ? fmtNum(estimatedBuyCost, 4) : fmtSignedNum(estimatedRealized)}
          valueClass={side === "sell" ? dirColor(estimatedRealized) : ""}
        />
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-3">
        <button
          type="submit"
          disabled={busy || !numericPrice || !numericShares || sellTooMuch || sellBlocked}
          className={side === "buy" ? primaryBtnCls : sellBtnCls}
        >
          {side === "buy" ? <TrendUp size={15} /> : <TrendDown size={15} />}
          {busy ? "记录中" : `确认${label}`}
        </button>
        {sellTooMuch && (
          <span className="text-sm text-[var(--color-up)]">
            {checkingToday && lockedToday > 0
              ? `今日最多可卖 ${fmtNum(sellableForDate, 0)} 股，另 ${fmtNum(lockedToday, 0)} 股需 T+1`
              : "卖出数量不能超过所选交易日的可卖持仓"}
          </span>
        )}
        {sellBlocked && !sellTooMuch && (
          <span className="text-sm text-[var(--color-up)]">
            今日新买，T+1 锁定，下一交易日才能卖出
          </span>
        )}
        {err && <span className="text-sm text-[var(--color-up)]">{err}</span>}
      </div>
    </form>
  );
}

function TradePreview({
  label,
  value,
  valueClass = "",
}: {
  label: string;
  value: string;
  valueClass?: string;
}) {
  return (
    <div className="rounded-lg border border-[var(--color-line-soft)] bg-[var(--color-surface)]/70 px-3 py-2">
      <div className="text-[11px] text-[var(--color-ink-faint)]">{label}</div>
      <div className={`tnum mt-1 text-sm font-semibold ${valueClass || "text-[var(--color-ink)]"}`}>
        {value}
      </div>
    </div>
  );
}

function ReviewPanel({ code, onClose }: { code: string; onClose: () => void }) {
  const [data, setData] = useState<PortfolioReview | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");

  useEffect(() => {
    let alive = true;
    setLoading(true);
    api
      .get<PortfolioReview>(`/api/portfolio/review/${code}`)
      .then((r) => {
        if (!alive) return;
        setData(r);
        setErr("");
      })
      .catch((e) => {
        if (!alive) return;
        setErr(e instanceof ApiError ? e.message : "复盘加载失败");
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [code]);

  const trades = data?.trades || [];
  const name = trades[0]?.name || code;

  return (
    <Card>
      <CardHead
        title={`${name} 交易复盘`}
        desc={`${code} · ${trades.length} 笔交易记录`}
        right={
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭交易复盘"
            className="grid h-11 w-11 place-items-center rounded-lg text-[var(--color-ink-faint)] transition-colors hover:bg-[var(--color-surface2)] hover:text-[var(--color-ink)]"
          >
            <X size={17} />
          </button>
        }
      />
      {loading ? (
        <Loading label="加载复盘" />
      ) : err ? (
        <p className="px-5 pb-5 text-sm text-[var(--color-up)]">{err}</p>
      ) : data ? (
        <div className="border-t border-[var(--color-line-soft)]">
          <KLineChart
            data={data.kline}
            take={160}
            tradeMarkers={trades.map((t) => ({
              side: t.side,
              price: t.price,
              shares: t.shares,
              trade_date: t.trade_date,
              note: t.note,
              realized_pnl: t.realized_pnl,
            }))}
          />
          <TradeList trades={trades} />
        </div>
      ) : null}
    </Card>
  );
}

function TradeList({ trades }: { trades: PortfolioTrade[] }) {
  if (!trades.length) return <EmptyState label="暂无买卖记录" />;
  return (
    <div className="border-t border-[var(--color-line-soft)] px-5 py-4">
      <div className="mb-3 text-sm font-medium text-[var(--color-ink)]">交易流水</div>
      <div className="grid gap-2 md:grid-cols-2">
        {trades.map((t) => {
          const buy = t.side === "buy";
          return (
            <div
              key={t.id}
              className={`rounded-lg border px-3 py-2 shadow-[inset_0_1px_0_rgba(255,255,255,0.03)] ${
                buy
                  ? "border-[var(--color-up)]/20 bg-[var(--color-up-soft)]/35"
                  : "border-[var(--color-down)]/20 bg-[var(--color-down-soft)]/35"
              }`}
            >
              <div className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-2">
                  <Pill tone={buy ? "accent" : "default"}>{buy ? "买入" : "卖出"}</Pill>
                  <span className="tnum text-xs text-[var(--color-ink-faint)]">{t.trade_date}</span>
                </div>
                <span className={`tnum text-sm ${dirColor(t.realized_pnl)}`}>
                  {buy ? "-" : fmtSignedNum(t.realized_pnl)}
                </span>
              </div>
              <div className="mt-2 grid grid-cols-3 gap-2 text-xs text-[var(--color-ink-soft)]">
                <span>
                  价格 <b className="tnum font-normal text-[var(--color-ink)]">{fmtNum(t.price)}</b>
                </span>
                <span>
                  数量{" "}
                  <b className="tnum font-normal text-[var(--color-ink)]">{fmtNum(t.shares, 0)}</b>
                </span>
                <span>
                  成本后{" "}
                  <b className="tnum font-normal text-[var(--color-ink)]">
                    {fmtNum(t.cost_after, 4)}
                  </b>
                </span>
              </div>
              {t.note && <p className="mt-2 text-xs text-[var(--color-ink-faint)]">{t.note}</p>}
            </div>
          );
        })}
      </div>
    </div>
  );
}

const inputCls =
  "min-h-11 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] px-3 py-2 text-base text-[var(--color-ink)] outline-none transition-colors placeholder:text-[var(--color-ink-faint)] focus:border-[var(--color-accent)] md:text-sm";

const primaryBtnCls =
  "flex min-h-11 items-center justify-center gap-1.5 rounded-full bg-[var(--color-accent)] px-5 py-2 text-sm font-semibold text-[#fcfcfd] transition-colors hover:bg-[var(--color-accent-strong)] disabled:opacity-50";

const sellBtnCls =
  "flex min-h-11 items-center justify-center gap-1.5 rounded-full bg-[var(--color-down)] px-5 py-2 text-sm font-semibold text-[var(--color-bg)] transition-colors hover:opacity-90 disabled:opacity-50";

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="flex flex-col gap-1.5">
      <span className="text-xs text-[var(--color-ink-faint)]">{label}</span>
      {children}
    </label>
  );
}
