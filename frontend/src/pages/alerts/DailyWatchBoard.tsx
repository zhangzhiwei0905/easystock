import { useEffect, useMemo, useState } from "react";
import {
  ArrowClockwise,
  ArrowsClockwise,
  BellSlash,
  CaretRight,
  Check,
  Plus,
  Trash,
  X,
} from "@phosphor-icons/react";
import { api, ApiError } from "../../api/client";
import { EmptyState, ErrorBox, Pill, Tabs } from "../../components/ui";
import StockLink from "../../components/StockLink";
import StockSearch, { type Hit } from "../../components/StockSearch";
import { dirColor, fmtNum, fmtPct } from "../../lib/format";
import MarketPulseBar from "./MarketPulseBar";
import PriceAxis, {
  type PriceBand,
  type PriceDayRange,
  type PriceMarker,
  type PriceMarkerStatus,
} from "./PriceAxis";

type PoolId = "holding" | "buy" | "wait" | "avoid" | "data_pending";
type SourceId = "holding" | "journal" | "manual";
type Filter = "all" | "holding" | "watch" | "action";

interface DashboardAction {
  event_id: number;
  code: string;
  name: string;
  kind: string;
  label: string;
  fired_at: string;
  reason: string;
  delivery_status: string;
}

type ActionState =
  | "wait"
  | "near"
  | "buy"
  | "add"
  | "hold"
  | "reduce"
  | "sell"
  | "avoid"
  | "data_pending";

interface ActionGuide {
  state: ActionState;
  title: string;
  reason: string;
  action: string;
  invalidation: string;
  trigger_price: number | null;
  invalidation_price: number | null;
  single_line: boolean;
  tone: "neutral" | "positive" | "warning" | "danger";
  gap_limit: number | null;
}

interface SuggestPreview {
  ok: boolean;
  reason?: string;
  s1?: number;
  s2?: number;
  ma5?: number;
  buy_zone?: number[];
  last_close?: number;
  last_date?: string;
  recent_high?: number;
  recent_low?: number;
  recent_days?: number;
}

export interface AxisRule {
  id: number;
  source: string;
  line: string;
  direction: string;
  price_level: number;
  status: PriceMarkerStatus;
  confirm: string;
  confirm_bars: number;
  confirmed_bars: number;
  fired_at: string | null;
  fired_price: number | null;
  note: string;
  plan_managed: number;
  notify: number;
}

export interface DashboardStock {
  code: string;
  name: string;
  role: "holding" | "watch";
  sources: { id: SourceId; journal_date?: string | null }[];
  pool: PoolId;
  state: string;
  quote: {
    price: number | null;
    change_pct: number | null;
    open: number | null;
    last_close: number | null;
    gap_pct: number | null;
    status: string;
    high?: number | null;
    low?: number | null;
    vol_ratio?: number | null;
    turnover_pct?: number | null;
    amount_wan?: number | null;
    amplitude_pct?: number | null;
    limit_up?: number | null;
    limit_down?: number | null;
  };
  position: {
    shares: number;
    avg_cost: number | null;
    market_value: number | null;
    today_buy_shares: number;
    sellable_shares: number;
    locked_shares: number;
    t1_locked: boolean;
  } | null;
  decision: {
    label: string;
    reason: string;
    current_action_key: string | null;
    can_trade: boolean;
    disabled_reason: string | null;
  };
  action_guide: ActionGuide;
  levels: {
    s1?: number;
    s2?: number;
    ma5?: number;
    buy_lo?: number;
    buy_hi?: number;
    gap_limit?: number;
  };
  axis_rules?: AxisRule[];
  notification: {
    muted_today: boolean;
    last_delivery_status: string | null;
    notified_kinds: string[];
  };
}

export interface AlertDashboardResp {
  version: number;
  date: string;
  as_of: string;
  market: { phase: string; quote_ttl_seconds: number; stale: boolean };
  summary: { stock_count: number; holding_count: number; pending_action_count: number };
  auction: {
    last_slot: string | null;
    status: string;
    member_count: number;
    delivered_at: string | null;
  };
  pools: { id: PoolId; count: number }[];
  actions: DashboardAction[];
  stocks: DashboardStock[];
}

const GUIDE_TONE: Record<ActionGuide["tone"], string> = {
  danger:
    "border-[var(--color-up)]/40 bg-[var(--color-up-soft)] text-[var(--color-up)]",
  warning:
    "border-[var(--color-gold)]/40 bg-[var(--color-gold-soft)] text-[var(--color-gold)]",
  positive:
    "border-[var(--color-accent)]/35 bg-[var(--color-accent-soft)] text-[var(--color-accent-strong)]",
  neutral:
    "border-[var(--color-line)] bg-[var(--color-surface2)] text-[var(--color-ink-soft)]",
};

const GUIDE_ORDER: Record<ActionState, number> = {
  sell: 0,
  reduce: 1,
  buy: 2,
  add: 3,
  near: 4,
  hold: 5,
  wait: 6,
  avoid: 7,
  data_pending: 8,
};

function money(value: number | null | undefined) {
  return value == null ? "—" : fmtNum(value);
}

function timeText(value: string) {
  return value.slice(11, 16) || value;
}

function describeRuleDetail(rule: AxisRule): string {
  const dir =
    rule.direction === "break_below"
      ? "跌破"
      : rule.direction === "cross_above"
        ? "涨破"
        : "触及";
  const confirm =
    rule.confirm === "tick"
      ? `${dir}即报`
      : rule.confirm_bars > 1
        ? `${dir}并站稳 ${rule.confirm_bars} 分钟`
        : `${dir}分钟确认`;

  if (rule.status === "fired") {
    const t = rule.fired_at ? rule.fired_at.slice(11, 16) : "";
    const p = rule.fired_price != null ? ` @${fmtNum(rule.fired_price)}` : "";
    return `${confirm} · ${t ? `${t} ` : ""}已触发${p}`;
  }
  if (rule.status === "watching") {
    return `${confirm} · 观察确认 ${rule.confirmed_bars}/${rule.confirm_bars}`;
  }
  if (rule.status === "paused") {
    return `${confirm} · 今日已静音`;
  }
  if (rule.status === "expired") {
    return `${confirm} · 已过期`;
  }
  return `${confirm} · 监控中`;
}

function buildStockAxisData(stock: DashboardStock): {
  markers: PriceMarker[];
  band: PriceBand | null;
  dayRange: PriceDayRange | null;
} {
  const levels = stock.levels || {};
  const rules = stock.axis_rules ?? [];

  const findRule = (line: string, direction?: string) =>
    rules.find(
      (r) =>
        r.line === line &&
        (direction == null || r.direction === direction),
    );

  const markers: PriceMarker[] = [];
  const s2 = levels.s2;
  const s1 = levels.s1;
  const ma5 = levels.ma5;
  const isHolding = stock.role === "holding";

  if (s2 != null) {
    const rule = findRule("s2");
    markers.push({
      id: rule ? `rule-${rule.id}` : "s2",
      label: isHolding ? "最后防线 · 卖出" : "失效线 · 跌破不碰",
      shortLabel: isHolding ? "卖" : "失效",
      price: s2,
      kind: "stop",
      status: rule?.status,
      muted: rule?.status === "paused" || rule?.status === "expired",
      detail: rule ? describeRuleDetail(rule) : "跌破即报 · 最后一道防线",
    });
  }

  if (ma5 != null && (s2 == null || ma5 > s2 * 1.001)) {
    const rule = findRule("ma5");
    if (isHolding || rule) {
      markers.push({
        id: rule ? `rule-${rule.id}` : "ma5",
        label: "减仓线 (MA5)",
        shortLabel: "减",
        price: ma5,
        kind: "reduce",
        status: rule?.status,
        muted: rule?.status === "paused" || rule?.status === "expired",
        detail: rule ? describeRuleDetail(rule) : "跌破 MA5 提示减仓",
      });
    }
  }

  const s1Distinct = s1 != null && (s2 == null || Math.abs(s1 - s2) > s2 * 0.0025);
  if (s1 != null && s1Distinct) {
    const rule = findRule("s1");
    markers.push({
      id: rule ? `rule-${rule.id}` : "s1",
      label: isHolding ? "加仓参考点 (S1)" : "回踩买点 (S1)",
      shortLabel: isHolding ? "加" : "买",
      price: s1,
      kind: isHolding ? "add" : "buy",
      status: rule?.status,
      muted: rule?.status === "paused" || rule?.status === "expired",
      detail: rule ? describeRuleDetail(rule) : "回踩支撑确认",
    });
  }

  if (!isHolding && levels.buy_lo != null) {
    const bzRule = findRule("buy_zone", "touch");
    const distinctFromS1 =
      s1 == null || Math.abs(levels.buy_lo - s1) > levels.buy_lo * 0.0025;
    const distinctFromS2 =
      s2 == null || Math.abs(levels.buy_lo - s2) > levels.buy_lo * 0.0025;
    if (bzRule && bzRule.notify === 1 && distinctFromS1 && distinctFromS2) {
      markers.push({
        id: `rule-${bzRule.id}`,
        label: "买入区间下沿",
        shortLabel: "买",
        price: levels.buy_lo,
        kind: "buy",
        status: bzRule.status,
        muted: bzRule.status === "paused" || bzRule.status === "expired",
        detail: describeRuleDetail(bzRule),
      });
    }
  }

  if (isHolding && stock.position?.avg_cost != null && stock.position.avg_cost > 0) {
    const cost = stock.position.avg_cost;
    const p = stock.quote.price;
    const pnl =
      p != null && p > 0
        ? `当前${p >= cost ? "浮盈" : "浮亏"} ${p >= cost ? "+" : ""}${((p / cost - 1) * 100).toFixed(2)}%`
        : "持仓平均成本";
    markers.push({
      id: "holding-cost",
      label: "持仓成本",
      shortLabel: "成本",
      price: cost,
      kind: "cost",
      detail: pnl,
    });
  }

  for (const rule of rules) {
    if (rule.line !== "custom") continue;
    markers.push({
      id: `rule-${rule.id}`,
      label: rule.note ? `自设 · ${rule.note}` : "自设提醒",
      shortLabel: "自设",
      price: rule.price_level,
      kind: "custom",
      status: rule.status,
      muted: rule.status === "paused" || rule.status === "expired",
      detail: describeRuleDetail(rule),
    });
  }

  const band: PriceBand | null =
    levels.buy_lo != null && levels.buy_hi != null
      ? {
          lo: Math.min(levels.buy_lo, levels.buy_hi),
          hi: Math.max(levels.buy_lo, levels.buy_hi),
          label: "参考买入区",
        }
      : null;

  const dayRange: PriceDayRange | null =
    stock.quote.high != null && stock.quote.low != null
      ? {
          low: stock.quote.low,
          high: stock.quote.high,
          open: stock.quote.open,
        }
      : null;

  return { markers, band, dayRange };
}

function LevelPriceAxis({
  levels,
  price,
  compact = true,
}: {
  levels: DashboardStock["levels"];
  price: number | null;
  compact?: boolean;
}) {
  const markers: PriceMarker[] = [];
  if (levels.s1 != null) {
    markers.push({ id: "s1", label: "买点线", shortLabel: "买", price: levels.s1, kind: "buy" });
  }
  if (levels.ma5 != null && (levels.s2 == null || levels.ma5 > levels.s2 * 1.001)) {
    markers.push({ id: "ma5", label: "减仓线", shortLabel: "减", price: levels.ma5, kind: "reduce" });
  }
  if (levels.s2 != null) {
    markers.push({ id: "s2", label: "最后防线", shortLabel: "卖", price: levels.s2, kind: "stop" });
  }
  const band =
    levels.buy_lo != null && levels.buy_hi != null
      ? {
          lo: Math.min(levels.buy_lo, levels.buy_hi),
          hi: Math.max(levels.buy_lo, levels.buy_hi),
          label: "参考买入区",
        }
      : null;
  if (markers.length === 0 && !band) return null;
  return (
    <PriceAxis
      price={price}
      markers={markers}
      band={band}
      rangeLabel="参考价位预览"
      compact={compact}
      showLegend
    />
  );
}

export default function DailyWatchBoard({
  data,
  prefillCode,
  detailsOpen,
  syncing,
  trading,
  updatedAt,
  onSync,
  onToggleDetails,
  onChanged,
}: {
  data: AlertDashboardResp;
  prefillCode: string;
  detailsOpen: boolean;
  syncing: boolean;
  trading: boolean;
  updatedAt: number;
  onSync: () => Promise<void>;
  onToggleDetails: () => void;
  onChanged: () => Promise<void>;
}) {
  const [filter, setFilter] = useState<Filter>("all");
  const [addOpen, setAddOpen] = useState(Boolean(prefillCode));
  const [pickedStock, setPickedStock] = useState({ code: prefillCode, name: "" });
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [preview, setPreview] = useState<SuggestPreview | null>(null);
  const [previewPrice, setPreviewPrice] = useState<number | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);

  // 选中股票后同时取建议线位和现价，加入前先用价格轴预览。
  useEffect(() => {
    const code = pickedStock.code;
    setPreview(null);
    setPreviewPrice(null);
    if (!/^\d{6}$/.test(code)) {
      setPreviewLoading(false);
      return;
    }
    let stopped = false;
    setPreviewLoading(true);
    Promise.allSettled([
      api.get<SuggestPreview>(`/api/alerts/suggest?code=${code}`),
      api.get<{ quote: { name?: string; price?: number } }>(`/api/stock/${code}/quote`),
    ]).then(([suggestResult, quoteResult]) => {
      if (stopped) return;
      if (suggestResult.status === "fulfilled") {
        setPreview(suggestResult.value);
      }
      if (quoteResult.status === "fulfilled") {
        setPreviewPrice(quoteResult.value.quote?.price ?? null);
        const name = quoteResult.value.quote?.name;
        if (name) {
          setPickedStock((current) =>
            current.code === code && !current.name ? { code, name } : current,
          );
        }
      }
      setPreviewLoading(false);
    });
    return () => {
      stopped = true;
    };
  }, [pickedStock.code]);

  const actionByCode = useMemo(
    () => new Map(data.actions.map((action) => [action.code, action])),
    [data.actions],
  );
  const stocks = useMemo(
    () =>
      [...data.stocks].sort((left, right) => {
        const actionDiff =
          GUIDE_ORDER[left.action_guide.state] - GUIDE_ORDER[right.action_guide.state];
        return actionDiff || left.code.localeCompare(right.code);
      }),
    [data.stocks],
  );
  const visibleStocks = useMemo(
    () =>
      stocks.filter((stock) => {
        if (filter === "holding") return stock.role === "holding";
        if (filter === "watch") return stock.role === "watch";
        if (filter === "action") {
          const pending = actionByCode.get(stock.code);
          return (
            (pending != null && pending.kind !== "avoid") ||
            ["sell", "reduce", "buy", "add", "near"].includes(stock.action_guide.state)
          );
        }
        return true;
      }),
    [actionByCode, filter, stocks],
  );

  const riskCount = stocks.filter(
    (stock) => stock.action_guide.state === "sell" || stock.action_guide.state === "reduce",
  ).length;
  const buyCount = stocks.filter((stock) =>
    ["near", "buy", "add"].includes(stock.action_guide.state),
  ).length;
  const holdingCount = stocks.filter((stock) => stock.role === "holding").length;

  function pickStock(code: string, hit?: Hit) {
    setError("");
    setMessage("");
    setPickedStock({ code, name: hit?.name || "" });
  }

  async function addStock(event: React.FormEvent) {
    event.preventDefault();
    const code = pickedStock.code.trim();
    if (!/^\d{6}$/.test(code)) {
      setError("请先选择要加入盯盘的股票");
      return;
    }
    setBusy("add");
    setError("");
    try {
      let name = pickedStock.name.trim();
      if (!name) {
        try {
          const quote = await api.get<{ quote: { name?: string } }>(`/api/stock/${code}/quote`);
          name = quote.quote?.name || "";
        } catch {
          /* 名称反查失败时由后端回退为代码 */
        }
      }
      const result = await api.post<{ created: boolean }>("/api/alerts/members", {
        code,
        name,
      });
      setPickedStock({ code: "", name: "" });
      setAddOpen(false);
      await onChanged();
      setMessage(result.created ? "已加入今日关注" : "股票已在盯盘中");
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "添加股票失败");
    } finally {
      setBusy("");
    }
  }

  async function acknowledge(code: string) {
    const action = actionByCode.get(code);
    if (!action) return;
    setBusy(`ack-${code}`);
    setError("");
    try {
      await api.post(`/api/alerts/actions/${action.event_id}/ack`);
      await onChanged();
      setMessage(`${action.name} 的提醒已标记为已处理`);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "标记失败");
    } finally {
      setBusy("");
    }
  }

  async function toggleMute(stock: DashboardStock) {
    setBusy(`mute-${stock.code}`);
    setError("");
    try {
      const muted = !stock.notification.muted_today;
      await api.put(`/api/alerts/members/${stock.code}/mute`, {
        trade_date: data.date,
        muted,
      });
      await onChanged();
      setMessage(muted ? `${stock.name} 今日 Bark 已静音` : `${stock.name} Bark 已恢复`);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "提醒设置失败");
    } finally {
      setBusy("");
    }
  }

  async function removeManual(stock: DashboardStock) {
    if (!window.confirm(`移除 ${stock.name} 的手动关注？持仓和日报来源不受影响。`)) return;
    setBusy(`remove-${stock.code}`);
    setError("");
    try {
      await api.del(`/api/alerts/members/${stock.code}?date=${data.date}`);
      await onChanged();
      setMessage("已移除手动关注");
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "移除失败");
    } finally {
      setBusy("");
    }
  }

  return (
    <div className="space-y-3.5">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-semibold text-[var(--color-ink)]">今日盯盘</h1>
            <Pill tone={trading ? "accent" : "default"}>
              {trading ? "实时 · 5s" : "已收盘"}
            </Pill>
            {data.market.stale && <Pill tone="gold">部分行情待确认</Pill>}
            <span className="tnum text-xs text-[var(--color-ink-faint)]">
              {data.date}
              {updatedAt > 0 && ` · ${new Date(updatedAt).toLocaleTimeString("zh-CN")}`}
            </span>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => {
              void onChanged();
            }}
            title="刷新"
            aria-label="刷新盯盘"
            className="grid h-9 w-9 place-items-center rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-soft)] hover:text-[var(--color-ink)]"
          >
            <ArrowClockwise size={16} />
          </button>
          <button
            type="button"
            onClick={() => void onSync()}
            disabled={syncing}
            className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] px-3 text-xs text-[var(--color-ink-soft)] hover:border-[var(--color-accent)]/50 disabled:opacity-60"
          >
            <ArrowsClockwise size={14} className={syncing ? "animate-spin" : ""} />
            {syncing ? "同步中" : "同步持仓"}
          </button>
          <button
            type="button"
            onClick={() => setAddOpen((open) => !open)}
            aria-expanded={addOpen}
            className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-[var(--color-accent)] px-3 text-xs font-medium text-white hover:bg-[var(--color-accent-strong)]"
          >
            {addOpen ? <X size={14} /> : <Plus size={14} weight="bold" />}
            {addOpen ? "收起" : "添加关注"}
          </button>
          <button
            type="button"
            onClick={onToggleDetails}
            aria-expanded={detailsOpen}
            className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] px-3 text-xs text-[var(--color-ink-soft)]"
          >
            高级设置
            <CaretRight size={13} className={detailsOpen ? "rotate-90" : ""} />
          </button>
        </div>
      </header>

      <MarketPulseBar trading={trading} />

      {error && <ErrorBox message={error} />}
      {message && (
        <div
          role="status"
          className="flex items-center justify-between gap-3 rounded-lg border border-[var(--color-accent)]/25 bg-[var(--color-accent-soft)] px-4 py-2 text-xs text-[var(--color-accent-strong)]"
        >
          <span>{message}</span>
          <button type="button" onClick={() => setMessage("")} aria-label="关闭提示" className="p-1">
            <X size={14} />
          </button>
        </div>
      )}

      {addOpen && (
        <form
          onSubmit={addStock}
          className="rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] p-3"
        >
          <div className="flex flex-col gap-2 sm:flex-row sm:items-start">
            <div className="min-w-0 flex-1">
              <StockSearch
                onPick={pickStock}
                clearOnPick
                showButton={false}
                placeholder="搜索要关注的股票：代码 / 名称或简写 / 拼音首字母"
              />
            </div>
            <button
              type="submit"
              disabled={busy === "add" || !pickedStock.code}
              className="min-h-12 rounded-lg bg-[var(--color-accent)] px-5 text-sm font-medium text-white transition-colors hover:bg-[color-mix(in_srgb,var(--color-accent)_88%,black)] disabled:cursor-not-allowed disabled:opacity-50"
            >
              {busy === "add" ? "加入中" : "加入"}
            </button>
          </div>
          {pickedStock.code ? (
            <div className="mt-2.5 flex items-center gap-2 text-xs text-[var(--color-ink-soft)]">
              已选
              <span className="font-medium text-[var(--color-ink)]">
                {pickedStock.name || pickedStock.code}
              </span>
              <span className="tnum text-[var(--color-ink-faint)]">{pickedStock.code}</span>
              <button
                type="button"
                onClick={() => setPickedStock({ code: "", name: "" })}
                title="清除已选"
                aria-label="清除已选股票"
                className="flex h-5 w-5 items-center justify-center rounded text-[var(--color-ink-faint)] hover:bg-[var(--color-surface2)] hover:text-[var(--color-ink)]"
              >
                <X size={11} />
              </button>
            </div>
          ) : (
            <p className="mt-2 text-[11px] text-[var(--color-ink-faint)]">
              输入名称简写、拼音首字母或 6 位代码，从候选中选一只股票
            </p>
          )}
          {previewLoading ? (
            <div className="mt-3 rounded-lg border border-[var(--color-line-soft)] bg-[var(--color-surface2)]/35 px-3 py-2 text-xs text-[var(--color-ink-faint)]">
              正在按最近日K准备参考价位…
            </div>
          ) : preview?.ok ? (
            <div className="mt-3 rounded-lg border border-[var(--color-line-soft)] bg-[var(--color-surface2)]/35 p-3">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <p className="text-xs font-medium text-[var(--color-ink)]">
                  加入后自动生成这些参考线
                </p>
                <p className="tnum text-[10px] text-[var(--color-ink-faint)]">
                  {preview.last_date} 收盘
                  {preview.last_close != null ? ` · ${fmtNum(preview.last_close)}` : ""}
                  {preview.recent_high != null && preview.recent_low != null
                    ? ` · 近${preview.recent_days ?? 20}日 ${fmtNum(preview.recent_low)}–${fmtNum(preview.recent_high)}`
                    : ""}
                </p>
              </div>
              <div className="mt-2">
                <LevelPriceAxis
                  levels={{
                    s1: preview.s1,
                    s2: preview.s2,
                    ma5: preview.ma5,
                    buy_lo: preview.buy_zone?.[0],
                    buy_hi: preview.buy_zone?.[1],
                  }}
                  price={previewPrice}
                />
              </div>
            </div>
          ) : null}
        </form>
      )}

      <section
        aria-labelledby="watch-list-title"
        className="rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)]"
      >
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-t-lg border-b border-[var(--color-line-soft)] px-4 py-2.5">
          <div className="flex flex-wrap items-center gap-3">
            <h2 id="watch-list-title" className="sr-only">
              盯盘列表
            </h2>
            <Tabs
              active={filter}
              onChange={(value) => setFilter(value as Filter)}
              tabs={[
                { key: "all", label: `全部 ${stocks.length}` },
                { key: "holding", label: `持仓 ${holdingCount}` },
                { key: "watch", label: `关注 ${stocks.length - holdingCount}` },
                { key: "action", label: `需操作 ${riskCount + buyCount}` },
              ]}
            />
          </div>
          {data.auction.last_slot && (
            <span className="text-[11px] text-[var(--color-ink-faint)]">
              {data.auction.last_slot} 竞价已{data.auction.status === "delivered" ? "送达" : "失败"}
            </span>
          )}
        </div>

        {visibleStocks.length === 0 ? (
          <EmptyState label="当前筛选下没有股票。昨日日报和手动关注的股票会自动出现在这里。" />
        ) : (
          <div className="divide-y divide-[var(--color-line-soft)]">
            {visibleStocks.map((stock) => {
              const action = actionByCode.get(stock.code);
              const position = stock.position;
              const guide = stock.action_guide;
              const { markers, band, dayRange } = buildStockAxisData(stock);

              const livePrice = stock.quote.price;
              const hasPnl =
                position != null &&
                position.avg_cost != null &&
                position.avg_cost > 0 &&
                livePrice != null &&
                livePrice > 0;
              const pnlPct = hasPnl
                ? ((livePrice as number) / (position.avg_cost as number) - 1) * 100
                : null;

              const nearLimitUp =
                stock.quote.limit_up != null &&
                livePrice != null &&
                livePrice >= stock.quote.limit_up * 0.98;
              const nearLimitDown =
                stock.quote.limit_down != null &&
                livePrice != null &&
                livePrice <= stock.quote.limit_down * 1.02;
              const highVol =
                stock.quote.vol_ratio != null && stock.quote.vol_ratio >= 1.8;

              return (
                <article
                  key={stock.code}
                  className="grid gap-3 px-4 py-4 transition-colors hover:bg-[var(--color-surface2)]/20 xl:grid-cols-[190px_96px_minmax(340px,1fr)_auto] xl:items-center"
                >
                  {/* Col 1: Identity (max 2 lines) */}
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-baseline gap-x-1.5 gap-y-1">
                      <StockLink
                        code={stock.code}
                        name={stock.name}
                        className="font-medium text-[var(--color-ink)] hover:text-[var(--color-accent-strong)]"
                      >
                        {stock.name}
                      </StockLink>
                      <span className="tnum text-[10px] text-[var(--color-ink-faint)]">
                        {stock.code}
                      </span>
                      {stock.role === "holding" && (
                        <span className="rounded bg-[var(--color-accent-soft)] px-1.5 py-0.5 text-[10px] leading-3 text-[var(--color-accent-strong)]">
                          持仓
                        </span>
                      )}
                    </div>
                    {position && (
                      <div className="tnum mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px]">
                        {pnlPct != null && (
                          <span className={`font-medium ${dirColor(pnlPct)}`}>
                            浮{pnlPct >= 0 ? "盈" : "亏"} {pnlPct >= 0 ? "+" : ""}
                            {pnlPct.toFixed(1)}%
                          </span>
                        )}
                        {position.locked_shares > 0 ? (
                          <span className="rounded bg-[var(--color-gold-soft)] px-1.5 py-0.5 text-[10px] text-[var(--color-gold)]">
                            T+1 锁定 {fmtNum(position.locked_shares, 0)}
                          </span>
                        ) : (
                          <span className="text-[var(--color-ink-faint)]">
                            可卖 {fmtNum(position.sellable_shares, 0)}股
                          </span>
                        )}
                      </div>
                    )}
                  </div>

                  {/* Col 2: Price (clean 2 lines) */}
                  <div className="flex flex-wrap items-baseline justify-between gap-x-2 xl:block xl:text-right">
                    <div className="tnum text-base font-semibold text-[var(--color-ink)]">
                      {money(livePrice)}
                    </div>
                    <div className="mt-0.5 flex items-center gap-1.5 xl:justify-end">
                      <span className={`tnum text-xs font-medium ${dirColor(stock.quote.change_pct)}`}>
                        {fmtPct(stock.quote.change_pct)}
                      </span>
                      {nearLimitUp ? (
                        <span className="rounded bg-[var(--color-up-soft)] px-1 text-[10px] text-[var(--color-up)]">
                          近涨停
                        </span>
                      ) : nearLimitDown ? (
                        <span className="rounded bg-[var(--color-down-soft)] px-1 text-[10px] text-[var(--color-down)]">
                          近跌停
                        </span>
                      ) : highVol ? (
                        <span className="tnum rounded bg-[var(--color-surface2)] px-1 text-[10px] text-[var(--color-ink-soft)]">
                          量{fmtNum(stock.quote.vol_ratio, 1)}
                        </span>
                      ) : null}
                    </div>
                  </div>

                  {/* Col 3: Horizontal PriceAxis Centerpiece */}
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span
                        className={`inline-flex shrink-0 rounded-md border px-2 py-0.5 text-xs font-semibold ${GUIDE_TONE[guide.tone]}`}
                      >
                        {guide.title}
                      </span>
                      <span className="min-w-0 truncate text-xs text-[var(--color-ink-soft)]">
                        {guide.action}
                      </span>
                      {stock.notification.muted_today && (
                        <span className="rounded bg-[var(--color-gold-soft)] px-1.5 py-0.5 text-[10px] text-[var(--color-gold)]">
                          已静音
                        </span>
                      )}
                    </div>

                    <div className="mt-2">
                      {markers.length > 0 || band ? (
                        <PriceAxis
                          price={livePrice}
                          markers={markers}
                          band={band}
                          dayRange={dayRange}
                          compact
                        />
                      ) : (
                        <p className="text-[11px] text-[var(--color-ink-faint)]">
                          {guide.reason}
                        </p>
                      )}
                    </div>
                  </div>

                  {/* Col 4: Subtle icon actions */}
                  <div className="flex items-center justify-end gap-0.5 text-[var(--color-ink-faint)]">
                    {action && (
                      <button
                        type="button"
                        onClick={() => void acknowledge(stock.code)}
                        disabled={busy === `ack-${stock.code}`}
                        title={`标记 ${timeText(action.fired_at)} 的${action.label}为已处理`}
                        aria-label={`标记 ${stock.name} 提醒为已处理`}
                        className="grid h-8 w-8 place-items-center rounded-md hover:bg-[var(--color-surface2)] hover:text-[var(--color-down)] disabled:opacity-50"
                      >
                        <Check size={15} />
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => void toggleMute(stock)}
                      disabled={busy === `mute-${stock.code}`}
                      title={stock.notification.muted_today ? "恢复 Bark" : "静音今日 Bark"}
                      aria-label={
                        stock.notification.muted_today
                          ? `恢复 ${stock.name} Bark`
                          : `静音 ${stock.name} Bark`
                      }
                      className={`grid h-8 w-8 place-items-center rounded-md hover:bg-[var(--color-surface2)] disabled:opacity-50 ${
                        stock.notification.muted_today ? "text-[var(--color-gold)]" : ""
                      }`}
                    >
                      <BellSlash size={15} />
                    </button>
                    {stock.sources.some((source) => source.id === "manual") && (
                      <button
                        type="button"
                        onClick={() => void removeManual(stock)}
                        disabled={busy === `remove-${stock.code}`}
                        title="移除手动关注"
                        aria-label={`移除 ${stock.name} 手动关注`}
                        className="grid h-8 w-8 place-items-center rounded-md hover:bg-[var(--color-surface2)] hover:text-[var(--color-up)] disabled:opacity-50"
                      >
                        <Trash size={15} />
                      </button>
                    )}
                    <StockLink
                      code={stock.code}
                      name={stock.name}
                      title="查看详情"
                      aria-label={`查看 ${stock.name} 详情`}
                      className="grid h-8 w-8 place-items-center rounded-md hover:bg-[var(--color-surface2)] hover:text-[var(--color-accent-strong)]"
                    >
                      <CaretRight size={15} />
                    </StockLink>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
}
