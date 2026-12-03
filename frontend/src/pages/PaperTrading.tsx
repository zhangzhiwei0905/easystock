import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { EChartsOption } from "echarts";
import {
  ArrowClockwise,
  ChartLineUp,
  Coins,
  Info,
  LockKey,
  Trash,
  Wallet,
} from "@phosphor-icons/react";
import {
  ApiError,
  api,
  clearToken,
  getToken,
  getUsername,
} from "../api/client";
import EChart, { chartTheme } from "../components/EChart";
import { Card, CardHead, EmptyState, ErrorBox, Loading, Pill, Stat } from "../components/ui";
import { dirColor, fmtNum, fmtPct } from "../lib/format";
import {
  paperActionMeta,
  usePaperNotifications,
  type PaperAction,
  type PaperTradeItem,
} from "../lib/paperNotifications";
import { useTheme } from "../lib/theme";
import { isTradingHours } from "../lib/trading";
import AuthGate from "./portfolio/AuthGate";

type PaperTrade = PaperTradeItem;

interface PaperSummary {
  initial_cash: number;
  cash: number;
  cash_reserve: number;
  cash_available: number;
  invested_ratio: number;
  market_value: number;
  equity: number;
  total_pnl: number;
  total_pnl_pct: number;
  today_pnl: number;
  today_pnl_pct: number;
  today_basis: string;
  today_basis_type: "snapshot" | "initial";
  realized_pnl: number;
  trade_count: number;
  position_count: number;
  started_on: string;
}

interface PaperPosition {
  user_id: number;
  code: string;
  name: string;
  shares: number;
  sellable_shares: number;
  locked_shares: number;
  t1_locked: boolean;
  avg_cost: number;
  price: number;
  market_value: number;
  pnl: number;
  pnl_pct: number;
  stop_price: number | null;
  reduce_price: number | null;
  buy_low: number | null;
  buy_high: number | null;
  reduce_done: number;
  breakeven_active: number;
  take_profit_done: number;
  rescue_add_done: number;
  effective_stop: number | null;
  stop_gap_pct: number | null;
  breakeven_trigger_price: number | null;
  take_profit_price: number | null;
  opened_at: string;
  levels_updated_on: string | null;
}

interface PaperDecision {
  id: number;
  trade_date: string;
  ts: string;
  code: string;
  name: string;
  action_label: string;
  reason_code: string;
  reason: string;
  price: number | null;
}

interface EquityPoint {
  trade_date: string;
  equity: number;
  cash: number;
  market_value: number;
  position_count: number;
}

interface PaperStrategy {
  initial_cash: number;
  open_ratio: number;
  add_ratio: number;
  max_position_ratio: number;
  max_positions: number;
  reduce_ratio: number;
  lot_size: number;
  min_cash_ratio: number;
  min_stop_cushion: number;
  rescue_add_drawdown: number;
  breakeven_trigger: number;
  take_profit_trigger: number;
  take_profit_ratio: number;
  t1: boolean;
  buy_fill: string;
  sell_fill: string;
  fee: string;
  add_rule: string;
  stop_rule: string;
  trend_rule: string;
  signal_source: string;
}

interface PaperOverview {
  account: {
    user_id: number;
    initial_cash: number;
    cash: number;
    started_on: string;
  };
  summary: PaperSummary;
  positions: PaperPosition[];
  trades: PaperTrade[];
  decisions: PaperDecision[];
  equity: EquityPoint[];
  strategy: PaperStrategy;
  monitor_enabled: boolean;
  as_of: string;
}

const REFRESH_MS = 15_000;
const ghostBtnCls =
  "flex min-h-11 items-center gap-1.5 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] px-3 py-2 text-sm font-medium text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-accent)]/45 hover:text-[var(--color-ink)] disabled:opacity-50";

function money(value: number | null | undefined) {
  return value == null ? "—" : fmtNum(value, 2);
}

function signedMoney(value: number | null | undefined) {
  if (value == null) return "—";
  return `${value > 0 ? "+" : ""}${fmtNum(value, 2)}`;
}

function timeText(value: string) {
  const date = value.slice(0, 10);
  const time = value.slice(11, 16);
  return time ? `${date.slice(5)} ${time}` : date;
}

function actionBadge(action: PaperAction, reasonCode?: string) {
  const meta = paperActionMeta(action, reasonCode);
  return (
    <span className={`inline-flex rounded-md border px-2 py-0.5 text-xs font-semibold ${meta.badgeClass}`}>
      {meta.label}
    </span>
  );
}

export default function PaperTrading() {
  const [authed, setAuthed] = useState(!!getToken());
  if (!authed) {
    return (
      <AuthGate
        title="登录查看模拟操盘"
        subtitle="模拟账户按账号独立记录，不会动用真实持仓"
        onAuthed={() => setAuthed(true)}
      />
    );
  }
  return <PaperTradingView onLogout={() => setAuthed(false)} />;
}

function PaperTradingView({ onLogout }: { onLogout: () => void }) {
  const [data, setData] = useState<PaperOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  const [busy, setBusy] = useState(false);
  const [trading, setTrading] = useState(isTradingHours);
  const timer = useRef<number | null>(null);
  const ackedUpToRef = useRef(0);
  const {
    unreadCount,
    lastSeenTradeId,
    ack,
    refresh: refreshNotifications,
  } = usePaperNotifications();

  useEffect(() => {
    const tick = window.setInterval(() => setTrading(isTradingHours()), 30_000);
    return () => window.clearInterval(tick);
  }, []);

  const load = useCallback(async () => {
    try {
      const result = await api.get<PaperOverview>("/api/paper");
      setData(result);
      setErr("");
      setUpdatedAt(new Date());
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        clearToken();
        onLogout();
        return;
      }
      setErr(error instanceof ApiError ? error.message : "加载模拟账户失败");
    } finally {
      setLoading(false);
    }
  }, [onLogout]);

  useEffect(() => {
    void load();
    if (!trading) return;
    timer.current = window.setInterval(() => void load(), REFRESH_MS);
    return () => {
      if (timer.current) window.clearInterval(timer.current);
    };
  }, [load, trading]);

  useEffect(() => {
    const latestId = data?.trades?.[0]?.id ?? 0;
    if (latestId <= 0) return;
    if ((unreadCount > 0 || latestId > lastSeenTradeId) && ackedUpToRef.current < latestId) {
      ackedUpToRef.current = latestId;
      void ack(latestId);
    }
  }, [data, unreadCount, lastSeenTradeId, ack]);

  async function resetAccount() {
    if (!window.confirm("重置会清空模拟账户的全部交易记录和资金曲线，确定继续吗？")) {
      return;
    }
    setBusy(true);
    try {
      await api.post("/api/paper/reset", { confirm: true });
      ackedUpToRef.current = 0;
      await Promise.all([load(), refreshNotifications()]);
    } catch (error) {
      setErr(error instanceof ApiError ? error.message : "重置失败");
    } finally {
      setBusy(false);
    }
  }

  if (loading) return <Loading label="加载模拟账户" />;
  if (!data) {
    return <ErrorBox message={err || "模拟账户暂不可用"} />;
  }

  const { summary, positions, trades, decisions, equity, strategy } = data;
  const todayDate = data.as_of.slice(0, 10);
  const totalPnlTone = dirColor(summary.total_pnl);
  const positive = summary.total_pnl >= 0;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-semibold text-[var(--color-ink)]">模拟操盘</h1>
            <Pill tone="gold">模拟成交 · 非实盘</Pill>
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-2 text-sm text-[var(--color-ink-soft)]">
            <span
              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium ${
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
              {trading ? "交易中 · 每15秒刷新" : "已收盘 · 记录保留"}
            </span>
            <span className="text-xs text-[var(--color-ink-faint)]">
              从 {summary.started_on} 开始，只记录之后触发的信号
            </span>
            {updatedAt && (
              <span className="tnum text-xs text-[var(--color-ink-faint)]">
                更新 {updatedAt.toLocaleTimeString("zh-CN")}
              </span>
            )}
            {getUsername() && (
              <span className="text-xs text-[var(--color-ink-faint)]">· {getUsername()}</span>
            )}
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="button" onClick={() => void load()} className={ghostBtnCls}>
            <ArrowClockwise size={15} /> 刷新
          </button>
          <button
            type="button"
            onClick={() => void resetAccount()}
            disabled={busy}
            className={ghostBtnCls}
          >
            <Trash size={15} /> 重置
          </button>
        </div>
      </div>

      <div className="flex items-start gap-3 rounded-lg border border-[var(--color-gold)]/30 bg-[var(--color-gold-soft)] px-4 py-3 text-sm leading-6 text-[var(--color-gold)]">
        <Info size={18} className="mt-0.5 shrink-0" />
        <div>
          <p>
            这里记录的是模拟成交，不会影响真实持仓或资金。触到目标价就按规则成交，
            不检查盘口深度；买入按目标线价，卖出和减仓按触发时现价。买点要等
            2 分钟站稳；同一只股票每天只买一次；跌破最后一道线当天不再买，
            止损后冷静 1 个交易日；账户始终保留 10% 现金。
          </p>
          {!data.monitor_enabled && (
            <p className="mt-1 font-semibold">
              当前盯盘引擎未开启，只会保留页面记录，不会自动产生新成交。
            </p>
          )}
        </div>
      </div>

      {err && <ErrorBox message={err} />}

      <Card className="grid grid-cols-2 divide-x divide-y divide-[var(--color-line-soft)] sm:grid-cols-3 xl:grid-cols-6">
        <Stat
          label="总资产"
          value={money(summary.equity)}
          sub={`起始 ${money(summary.initial_cash)}`}
        />
        <Stat
          label="累计收益"
          value={signedMoney(summary.total_pnl)}
          valueClass={totalPnlTone}
          sub={fmtPct(summary.total_pnl_pct)}
        />
        <Stat
          label="今日盈亏"
          value={signedMoney(summary.today_pnl)}
          valueClass={dirColor(summary.today_pnl)}
          sub={
            summary.today_basis_type === "initial"
              ? "较初始资金"
              : `较 ${summary.today_basis.slice(5)} 收盘`
          }
        />
        <Stat
          label="可用现金"
          value={money(summary.cash_available)}
          sub={`总现金 ${money(summary.cash)} · 保留 ${money(summary.cash_reserve)}`}
        />
        <Stat
          label="持仓市值"
          value={money(summary.market_value)}
          sub={`${summary.position_count} 只 · 仓位 ${fmtNum(summary.invested_ratio, 1)}%`}
        />
        <Stat
          label="已操作"
          value={`${summary.trade_count} 次`}
          sub={`已实现 ${signedMoney(summary.realized_pnl)}`}
          valueClass="text-[var(--color-ink)]"
        />
      </Card>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <div className="min-w-0">
          <EquityCard data={equity} initialCash={summary.initial_cash} positive={positive} />
        </div>
        <div className="min-w-0">
          <StrategyCard strategy={strategy} />
        </div>
      </div>

      <Card>
        <CardHead
          title="当前模拟持仓"
          desc={
            positions.length
              ? `${positions.length} 只；最后一道线和减仓线每天重算，保本后止损上移到成本价`
              : "等待观察池出现真正可执行的买点"
          }
          right={<Pill tone="accent">{summary.position_count}/{strategy.max_positions} 只</Pill>}
        />
        {positions.length ? (
          <PositionsTable rows={positions} />
        ) : (
          <EmptyState label="还没有模拟持仓。买点触发后会自动建仓，过程会记录在下方交易流水里。" />
        )}
      </Card>

      <Card>
        <CardHead
          title="交易流水"
          desc="每一笔模拟成交的时间、触发价、成交价、股数、费用和成交后现金"
          right={<Pill>{trades.length} 条</Pill>}
        />
        {trades.length ? <TradesTable rows={trades} todayDate={todayDate} /> : (
          <EmptyState label="还没有成交。等第一买点触发，建仓会自动记在这里。" />
        )}
      </Card>

      <Card>
        <CardHead
          title="看到但没做"
          desc="离止损太近、亏损不加仓、保留现金、冷静期、T+1 和“今天别碰”都会留痕"
          right={<Pill tone="gold">{decisions.length} 条</Pill>}
        />
        {decisions.length ? <DecisionsTable rows={decisions} /> : (
          <EmptyState label="暂时没有需要跳过的信号。" />
        )}
      </Card>
    </div>
  );
}

function EquityCard({
  data,
  initialCash,
  positive,
}: {
  data: EquityPoint[];
  initialCash: number;
  positive: boolean;
}) {
  const { theme } = useTheme();
  const c = chartTheme(theme);
  const option = useMemo<EChartsOption>(() => {
    const dates = data.map((point) => point.trade_date.slice(5));
    const values = data.map((point) => point.equity);
    const lineColor = positive ? c.up : c.down;
    return {
      backgroundColor: "transparent",
      animation: false,
      tooltip: {
        trigger: "axis",
        ...c.tooltip,
      },
      grid: { left: 62, right: 20, top: 28, bottom: 32 },
      xAxis: {
        type: "category",
        data: dates,
        boundaryGap: false,
        ...c.axis,
      },
      yAxis: {
        type: "value",
        scale: true,
        ...c.axis,
        axisLabel: {
          color: c.inkSoft,
          fontSize: 11,
          formatter: (value: number) => fmtNum(value / 10_000, 2) + "万",
        },
      },
      series: [
        {
          name: "总资产",
          type: "line",
          data: values,
          smooth: true,
          showSymbol: data.length <= 20,
          symbolSize: 6,
          lineStyle: { color: lineColor, width: 2.5 },
          itemStyle: { color: lineColor },
          areaStyle: { color: lineColor, opacity: 0.09 },
          markLine: {
            silent: true,
            symbol: "none",
            label: {
              formatter: "起始资金",
              color: c.inkFaint,
              fontSize: 10,
              position: "insideEndTop",
            },
            lineStyle: { color: c.inkFaint, type: "dashed", width: 1, opacity: 0.6 },
            data: [{ yAxis: initialCash }],
          },
        },
      ],
    };
  }, [c, data, initialCash, positive]);

  return (
    <Card className="h-full">
      <CardHead
        title="资金曲线"
        desc="每天收盘前记录一次净值；盘中打开页面也会更新当天点位"
        right={<Pill tone={positive ? "up" : "down"}>{positive ? "累计盈利" : "累计亏损"}</Pill>}
      />
      <div className="min-w-0 px-1 pb-2">
        {data.length ? (
          <EChart option={option} height={292} />
        ) : (
          <EmptyState label="账户净值会在第一次打开后开始记录" />
        )}
      </div>
    </Card>
  );
}

function StrategyCard({ strategy }: { strategy: PaperStrategy }) {
  const rows = [
    ["初始资金", money(strategy.initial_cash)],
    ["首次建仓", `总资产的 ${Math.round(strategy.open_ratio * 100)}%`],
    ["加仓", `每次 ${Math.round(strategy.add_ratio * 100)}%`],
    ["单只上限", `${Math.round(strategy.max_position_ratio * 100)}%`],
    ["最多持有", `${strategy.max_positions} 只`],
    ["保留现金", `至少 ${Math.round(strategy.min_cash_ratio * 100)}%`],
    ["减仓", `跌破减仓线减一半`],
    ["止盈", `浮盈 ${Math.round(strategy.take_profit_trigger * 100)}% 卖一半`],
  ];
  return (
    <Card className="h-full">
      <CardHead title="模拟规则" desc="不会照搬真实成交，只看是否触到规则价" />
      <div className="grid grid-cols-2 divide-x divide-y divide-[var(--color-line-soft)] border-y border-[var(--color-line-soft)]">
        {rows.map(([label, value]) => (
          <div key={label} className="px-4 py-3">
            <div className="text-[11px] text-[var(--color-ink-faint)]">{label}</div>
            <div className="tnum mt-1 text-sm font-semibold text-[var(--color-ink)]">
              {value}
            </div>
          </div>
        ))}
      </div>
      <div className="space-y-3 px-4 py-4 text-xs leading-5 text-[var(--color-ink-faint)] sm:px-5">
        <p className="flex gap-2">
          <LockKey size={15} className="mt-0.5 shrink-0" />
          <span>
            {strategy.lot_size} 股一手；买入当天不能卖。{strategy.stop_rule}。
          </span>
        </p>
        <p className="flex gap-2">
          <Wallet size={15} className="mt-0.5 shrink-0" />
          <span>{strategy.fee}。</span>
        </p>
        <p className="flex gap-2">
          <Coins size={15} className="mt-0.5 shrink-0" />
          <span>
            {strategy.buy_fill}；{strategy.sell_fill}。
          </span>
        </p>
        <p className="flex gap-2">
          <ChartLineUp size={15} className="mt-0.5 shrink-0" />
          <span>{strategy.add_rule}。</span>
        </p>
        <p className="flex gap-2">
          <ChartLineUp size={15} className="mt-0.5 shrink-0" />
          <span>{strategy.trend_rule}。</span>
        </p>
        <p className="flex gap-2">
          <Info size={15} className="mt-0.5 shrink-0" />
          <span>{strategy.signal_source}。</span>
        </p>
      </div>
    </Card>
  );
}

function PositionState({ row }: { row: PaperPosition }) {
  const badges: { text: string; className: string }[] = [];
  if (row.breakeven_active) {
    badges.push({
      text: "保本",
      className:
        "border-[var(--color-gold)]/35 bg-[var(--color-gold-soft)] text-[var(--color-gold)]",
    });
  }
  if (row.take_profit_done) {
    badges.push({
      text: "已止盈一半",
      className:
        "border-[var(--color-gold)]/35 bg-[var(--color-gold-soft)] text-[var(--color-gold)]",
    });
  }
  if (row.reduce_done) {
    badges.push({
      text: "本波已减",
      className:
        "border-[var(--color-down)]/35 bg-[var(--color-down-soft)] text-[var(--color-down)]",
    });
  }
  if (row.rescue_add_done) {
    badges.push({
      text: "补仓已用",
      className:
        "border-[var(--color-line)] bg-[var(--color-surface2)] text-[var(--color-ink-soft)]",
    });
  }
  return (
    <div>
      <div className="flex flex-wrap gap-1">
        {badges.length ? (
          badges.map((badge) => (
            <span
              key={badge.text}
              className={`inline-flex rounded border px-1.5 py-0.5 text-[11px] font-medium ${badge.className}`}
            >
              {badge.text}
            </span>
          ))
        ) : (
          <span className="text-xs text-[var(--color-ink-faint)]">正常持有</span>
        )}
      </div>
      {row.take_profit_price != null && !row.take_profit_done && (
        <div className="tnum mt-1 text-[11px] text-[var(--color-ink-faint)]">
          止盈参考 {fmtNum(row.take_profit_price, 2)}
        </div>
      )}
    </div>
  );
}

function PositionsTable({ rows }: { rows: PaperPosition[] }) {
  return (
    <>
      <div className="hidden overflow-x-auto border-t border-[var(--color-line-soft)] lg:block">
        <table className="w-full min-w-[1120px] text-sm">
          <thead>
            <tr className="bg-[var(--color-surface2)]/55 text-[11px] font-medium text-[var(--color-ink-faint)]">
              {[
                "股票",
                "持仓 / 可卖",
                "成本 / 现价",
                "市值",
                "浮动盈亏",
                "最后一道线",
                "减仓线",
                "下一次加仓参考",
                "状态",
              ].map(
                (label, index) => (
                  <th
                    key={label}
                    className={`px-4 py-2.5 font-normal ${
                      index === 0 || index === 8 ? "text-left" : "text-right"
                    }`}
                  >
                    {label}
                  </th>
                )
              )}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.code} className="border-t border-[var(--color-line-soft)]">
                <td className="px-4 py-3">
                  <div className="font-semibold text-[var(--color-ink)]">{row.name}</div>
                  <div className="tnum mt-0.5 text-xs text-[var(--color-ink-faint)]">
                    {row.code}
                  </div>
                </td>
                <td className="tnum px-4 py-3 text-right text-[var(--color-ink)]">
                  {row.shares} 股
                  <div className="mt-0.5 text-xs text-[var(--color-ink-faint)]">
                    可卖 {row.sellable_shares}
                    {row.locked_shares > 0 ? ` · 锁定 ${row.locked_shares}` : ""}
                  </div>
                </td>
                <td className="tnum px-4 py-3 text-right">
                  <div>{fmtNum(row.avg_cost, 3)}</div>
                  <div className="mt-0.5 text-xs text-[var(--color-ink-faint)]">
                    现价 {fmtNum(row.price, 3)}
                  </div>
                </td>
                <td className="tnum px-4 py-3 text-right">{money(row.market_value)}</td>
                <td className={`tnum px-4 py-3 text-right ${dirColor(row.pnl)}`}>
                  <div>{signedMoney(row.pnl)}</div>
                  <div className="mt-0.5 text-xs">{fmtPct(row.pnl_pct)}</div>
                </td>
                <td className="tnum px-4 py-3 text-right text-[var(--color-up)]">
                  {row.effective_stop == null ? "待重算" : fmtNum(row.effective_stop, 2)}
                  {row.breakeven_active ? (
                    <div className="mt-0.5 text-xs text-[var(--color-gold)]">保本线</div>
                  ) : row.stop_gap_pct != null ? (
                    <div className="mt-0.5 text-xs text-[var(--color-ink-faint)]">
                      距现价 {fmtPct(row.stop_gap_pct)}
                    </div>
                  ) : null}
                </td>
                <td className="tnum px-4 py-3 text-right text-[var(--color-gold)]">
                  {row.reduce_price == null ? "—" : fmtNum(row.reduce_price, 2)}
                  {row.reduce_done ? (
                    <div className="mt-0.5 text-xs text-[var(--color-ink-faint)]">
                      本波已减，等站回
                    </div>
                  ) : null}
                </td>
                <td className="tnum px-4 py-3 text-right">
                  {row.buy_low == null
                    ? "—"
                    : row.buy_high == null || row.buy_low === row.buy_high
                      ? fmtNum(row.buy_low, 2)
                      : `${fmtNum(row.buy_low, 2)}–${fmtNum(row.buy_high, 2)}`}
                </td>
                <td className="px-4 py-3">
                  <PositionState row={row} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="space-y-2 border-t border-[var(--color-line-soft)] p-2 lg:hidden">
        {rows.map((row) => (
          <div key={row.code} className="rounded-lg border border-[var(--color-line-soft)] p-3">
            <div className="flex items-start justify-between gap-3">
              <div>
                <div className="font-semibold text-[var(--color-ink)]">{row.name}</div>
                <div className="tnum mt-0.5 text-xs text-[var(--color-ink-faint)]">{row.code}</div>
              </div>
              <div className={`tnum text-right ${dirColor(row.pnl)}`}>
                <div className="font-semibold">{signedMoney(row.pnl)}</div>
                <div className="mt-0.5 text-xs">{fmtPct(row.pnl_pct)}</div>
              </div>
            </div>
            <div className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 text-xs">
              <div className="text-[var(--color-ink-faint)]">
                持仓 <span className="tnum text-[var(--color-ink)]">{row.shares} 股</span>
              </div>
              <div className="text-right text-[var(--color-ink-faint)]">
                可卖 <span className="tnum text-[var(--color-ink)]">{row.sellable_shares} 股</span>
              </div>
              <div className="text-[var(--color-ink-faint)]">
                成本 <span className="tnum text-[var(--color-ink)]">{fmtNum(row.avg_cost, 3)}</span>
              </div>
              <div className="text-right text-[var(--color-ink-faint)]">
                现价 <span className="tnum text-[var(--color-ink)]">{fmtNum(row.price, 3)}</span>
              </div>
              <div className="text-[var(--color-ink-faint)]">
                最后一道线{" "}
                <span className="tnum text-[var(--color-up)]">
                  {row.effective_stop == null ? "待重算" : fmtNum(row.effective_stop, 2)}
                </span>
                {row.breakeven_active && (
                  <span className="ml-1 text-[var(--color-gold)]">保本</span>
                )}
              </div>
              <div className="text-right text-[var(--color-ink-faint)]">
                减仓线{" "}
                <span className="tnum text-[var(--color-gold)]">
                  {row.reduce_price == null ? "—" : fmtNum(row.reduce_price, 2)}
                </span>
              </div>
            </div>
            <div className="mt-2">
              <PositionState row={row} />
            </div>
            {row.t1_locked && (
              <p className="mt-2 text-xs text-[var(--color-ink-faint)]">
                今天买入的 {row.locked_shares} 股还需 T+1，暂不可卖。
              </p>
            )}
            {row.buy_low != null && (
              <p className="mt-2 text-xs text-[var(--color-ink-faint)]">
                下一次加仓参考{" "}
                <span className="tnum text-[var(--color-ink-soft)]">
                  {row.buy_high == null || row.buy_low === row.buy_high
                    ? fmtNum(row.buy_low, 2)
                    : `${fmtNum(row.buy_low, 2)}–${fmtNum(row.buy_high, 2)}`}
                </span>
              </p>
            )}
          </div>
        ))}
      </div>
    </>
  );
}

function TradesTable({ rows, todayDate }: { rows: PaperTrade[]; todayDate: string }) {
  return (
    <>
      <div className="hidden max-h-[720px] overflow-auto border-t border-[var(--color-line-soft)] md:block">
        <table className="w-full min-w-[980px] text-sm">
          <thead className="sticky top-0 z-10">
            <tr className="bg-[var(--color-surface2)] text-[11px] font-medium text-[var(--color-ink-faint)]">
              {["时间", "操作", "股票", "触发价 / 成交价", "股数", "成交额", "费用", "成交后现金", "原因"].map(
                (label, index) => (
                  <th
                    key={label}
                    className={`whitespace-nowrap px-4 py-2.5 font-normal ${
                      index === 0 || index === 2 || index === 8 ? "text-left" : "text-right"
                    }`}
                  >
                    {label}
                  </th>
                )
              )}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id} className="border-t border-[var(--color-line-soft)] align-top">
                <td className="tnum whitespace-nowrap px-4 py-3 text-xs text-[var(--color-ink-faint)]">
                  <div className="flex items-center gap-1.5">
                    <span>{timeText(row.ts)}</span>
                    {row.trade_date === todayDate && <Pill tone="accent">今日</Pill>}
                  </div>
                </td>
                <td className="px-4 py-3 text-right">
                  {actionBadge(row.action, row.reason_code)}
                </td>
                <td className="px-4 py-3">
                  <div className="font-medium text-[var(--color-ink)]">{row.name}</div>
                  <div className="tnum mt-0.5 text-xs text-[var(--color-ink-faint)]">{row.code}</div>
                </td>
                <td className="tnum whitespace-nowrap px-4 py-3 text-right">
                  <div>{fmtNum(row.trigger_price, 3)}</div>
                  <div className="mt-0.5 text-xs text-[var(--color-ink-faint)]">
                    成交 {fmtNum(row.fill_price, 3)}
                  </div>
                </td>
                <td className="tnum px-4 py-3 text-right">{row.shares}</td>
                <td className="tnum px-4 py-3 text-right">{money(row.amount)}</td>
                <td className="tnum px-4 py-3 text-right text-[var(--color-ink-faint)]">
                  {money(row.fee)}
                </td>
                <td className="tnum px-4 py-3 text-right">{money(row.cash_after)}</td>
                <td className="max-w-[280px] px-4 py-3 text-xs leading-5 text-[var(--color-ink-soft)]">
                  <div>{row.reason}</div>
                  {(row.action === "sell" || row.action === "reduce") && (
                    <div className={`tnum mt-1 ${dirColor(row.realized_pnl)}`}>
                      本笔已实现 {signedMoney(row.realized_pnl)}
                    </div>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="space-y-2 border-t border-[var(--color-line-soft)] p-2 md:hidden">
        {rows.map((row) => (
          <div key={row.id} className="rounded-lg border border-[var(--color-line-soft)] p-3">
            <div className="flex items-start justify-between gap-3">
              <div>
                <div className="flex items-center gap-2">
                  {actionBadge(row.action, row.reason_code)}
                  <span className="font-semibold text-[var(--color-ink)]">{row.name}</span>
                </div>
                <div className="tnum mt-1 flex flex-wrap items-center gap-1.5 text-xs text-[var(--color-ink-faint)]">
                  <span>{row.code} · {timeText(row.ts)}</span>
                  {row.trade_date === todayDate && <Pill tone="accent">今日</Pill>}
                </div>
              </div>
              <div className="tnum text-right text-sm font-semibold text-[var(--color-ink)]">
                {row.shares} 股
                <div className="mt-0.5 text-xs font-normal text-[var(--color-ink-faint)]">
                  @ {fmtNum(row.fill_price, 3)}
                </div>
              </div>
            </div>
            <p className="mt-2 text-xs leading-5 text-[var(--color-ink-soft)]">{row.reason}</p>
            <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-[var(--color-ink-faint)]">
              <span className="tnum">成交额 {money(row.amount)}</span>
              <span className="tnum">费用 {money(row.fee)}</span>
              <span className="tnum">现金 {money(row.cash_after)}</span>
              {(row.action === "sell" || row.action === "reduce") && (
                <span className={`tnum ${dirColor(row.realized_pnl)}`}>
                  已实现 {signedMoney(row.realized_pnl)}
                </span>
              )}
            </div>
          </div>
        ))}
      </div>
    </>
  );
}

function DecisionsTable({ rows }: { rows: PaperDecision[] }) {
  return (
    <div className="divide-y divide-[var(--color-line-soft)] border-t border-[var(--color-line-soft)]">
      {rows.map((row) => (
        <div
          key={row.id}
          className="flex flex-col gap-2 px-4 py-3 sm:flex-row sm:items-start sm:justify-between sm:px-5"
        >
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium text-[var(--color-ink)]">{row.name}</span>
              <span className="tnum text-xs text-[var(--color-ink-faint)]">{row.code}</span>
              <Pill tone={row.reason_code === "skip_t1" ? "gold" : "default"}>
                {row.action_label}
              </Pill>
            </div>
            <p className="mt-1.5 text-xs leading-5 text-[var(--color-ink-soft)]">{row.reason}</p>
          </div>
          <div className="tnum shrink-0 text-left text-xs text-[var(--color-ink-faint)] sm:text-right">
            <div>{timeText(row.ts)}</div>
            {row.price != null && <div className="mt-0.5">触发价 {fmtNum(row.price, 3)}</div>}
          </div>
        </div>
      ))}
    </div>
  );
}
