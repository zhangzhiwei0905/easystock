import { useMemo, useRef, useState } from "react";
import {
  ArrowCounterClockwise,
  ArrowsClockwise,
  BellRinging,
  BellSlash,
  Briefcase,
  CaretRight,
  Check,
  CheckCircle,
  ClockCountdown,
  CloudWarning,
  Plus,
  Prohibit,
  ShoppingCartSimple,
  X,
} from "@phosphor-icons/react";
import { EmptyState, Tabs } from "../components/ui";
import StockLink from "../components/StockLink";
import StockSearch, { type Hit } from "../components/StockSearch";
import { dirColor, fmtPct } from "../lib/format";

type PoolId = "holding" | "buy" | "wait" | "avoid" | "pending";
type Source = "holding" | "journal" | "manual";
type Filter = "all" | "actions" | Source;

interface TradeStep {
  label: string;
  price: string;
  condition: string;
  state: "done" | "current" | "upcoming";
}

interface Stock {
  code: string;
  name: string;
  sources: Source[];
  pool: PoolId;
  price: number | null;
  change: number | null;
  status: string;
  nextAction: string;
  reason: string;
  action?: {
    label: string;
    price: string;
    detail: string;
    time: string;
  };
  levels: { label: string; value: string }[];
  steps: TradeStep[];
  evidence: string[];
  notified: string;
  spark: number[];
}

const SOURCE_LABEL: Record<Source, string> = {
  holding: "持仓",
  journal: "日报",
  manual: "手动",
};

const POOLS: {
  id: PoolId;
  label: string;
  description: string;
  icon: typeof Briefcase;
}[] = [
  { id: "holding", label: "持仓管理", description: "加仓 · 减仓 · 卖出", icon: Briefcase },
  { id: "buy", label: "待买区", description: "买点已经确认", icon: ShoppingCartSimple },
  { id: "wait", label: "等待区", description: "趋势仍在观察", icon: ClockCountdown },
  { id: "avoid", label: "不考虑区", description: "破位或逻辑失效", icon: Prohibit },
  { id: "pending", label: "数据待确认", description: "暂缓产生信号", icon: CloudWarning },
];

const INITIAL_STOCKS: Stock[] = [
  {
    code: "300750",
    name: "宁德时代",
    sources: ["holding", "manual"],
    pool: "holding",
    price: 372.46,
    change: 1.84,
    status: "可加仓",
    nextAction: "371.80 附近第一批加仓",
    reason: "回踩 MA5 后连续 2 根 1 分钟 K 线站稳，趋势仍然完整。",
    action: {
      label: "第一批加仓",
      price: "371.80 附近",
      detail: "MA5 回踩确认，2/2 根 K 线站稳",
      time: "10:24",
    },
    levels: [
      { label: "加仓参考", value: "371.80" },
      { label: "减仓警戒", value: "365.20" },
      { label: "MA5", value: "370.96" },
    ],
    steps: [
      { label: "第一批加仓", price: "371.80 附近", condition: "MA5 上方站稳 2 根 K 线", state: "current" },
      { label: "第二批加仓", price: "368.60 附近", condition: "缩量回踩后重新转强", state: "upcoming" },
      { label: "减仓警戒", price: "365.20", condition: "跌破 S2 且反弹未收回", state: "upcoming" },
    ],
    evidence: ["现价位于 MA5 上方 0.40%", "连续 2 根已完成 K 线收在 371.80 上方", "量能未出现放量滞涨"],
    notified: "10:24 加仓提醒已送达 Bark",
    spark: [366, 367, 366.4, 368.2, 369.1, 368.7, 370.4, 371.2, 370.8, 372.1, 371.8, 372.46],
  },
  {
    code: "002475",
    name: "立讯精密",
    sources: ["holding"],
    pool: "holding",
    price: 52.18,
    change: -2.36,
    status: "减仓警戒",
    nextAction: "52.10 附近先减仓 1/3",
    reason: "跌破 S2 后反弹未收回，先降低风险，不等同于清仓信号。",
    action: {
      label: "减仓 1/3",
      price: "52.10 附近",
      detail: "跌破 S2 52.30，反弹确认未收回",
      time: "10:21",
    },
    levels: [
      { label: "减仓参考", value: "52.10" },
      { label: "S2 支撑", value: "52.30" },
      { label: "趋势卖出", value: "50.86" },
    ],
    steps: [
      { label: "第一批减仓", price: "52.10 附近", condition: "S2 下方反弹确认受阻", state: "current" },
      { label: "第二批减仓", price: "51.40 附近", condition: "下一级支撑继续失守", state: "upcoming" },
      { label: "卖出节点", price: "50.86 下方", condition: "MA5 与 S2 同步走弱", state: "upcoming" },
    ],
    evidence: ["S2 52.30 已跌破", "最近两次反弹均未收回支撑位", "当前仅触发减仓警戒，未触发清仓"],
    notified: "10:21 减仓提醒已送达 Bark",
    spark: [53.9, 53.7, 53.8, 53.3, 53.1, 52.8, 52.65, 52.3, 52.42, 52.28, 52.2, 52.18],
  },
  {
    code: "000678",
    name: "襄阳轴承",
    sources: ["journal", "manual"],
    pool: "buy",
    price: 14.82,
    change: 3.28,
    status: "已到买点",
    nextAction: "14.75～14.85 第一批建仓",
    reason: "支撑位 14.75 已连续 2 根 K 线确认，不是盘中一触即买。",
    action: {
      label: "第一批建仓",
      price: "14.75～14.85",
      detail: "站稳 S1 14.75，2/2 根 K 线确认",
      time: "10:18",
    },
    levels: [
      { label: "买入区间", value: "14.75～14.85" },
      { label: "S1 支撑", value: "14.75" },
      { label: "失效位置", value: "14.42" },
    ],
    steps: [
      { label: "第一批建仓", price: "14.75～14.85", condition: "站稳 S1，连续 2 根 K 线确认", state: "current" },
      { label: "第二批建仓", price: "14.58～14.66", condition: "回踩不破并再次转强", state: "upcoming" },
      { label: "第三批建仓", price: "突破 15.20", condition: "放量突破后回踩确认", state: "upcoming" },
    ],
    evidence: ["昨日日报买入区间为 14.60～14.90", "现价处于区间中部，未高开追价", "S1 上方已完成 2 根 K 线确认"],
    notified: "10:18 第一批买点已送达 Bark",
    spark: [14.51, 14.56, 14.62, 14.58, 14.66, 14.7, 14.76, 14.72, 14.79, 14.77, 14.84, 14.82],
  },
  {
    code: "002045",
    name: "国光电器",
    sources: ["journal"],
    pool: "wait",
    price: 15.26,
    change: -0.71,
    status: "等待确认",
    nextAction: "观察 15.18，尚需 1 根 K 线确认",
    reason: "价格已回到支撑附近，但站稳确认只有 1/2 根，暂不买。",
    levels: [
      { label: "观察支撑", value: "15.18" },
      { label: "买入上沿", value: "15.46" },
      { label: "失效位置", value: "14.92" },
    ],
    steps: [
      { label: "等待支撑确认", price: "15.18 上方", condition: "当前仅 1/2 根 K 线站稳", state: "current" },
      { label: "第一批建仓", price: "15.18～15.32", condition: "确认完成后才进入待买区", state: "upcoming" },
      { label: "第二批建仓", price: "等待新节点", condition: "第一批出现后重新评估", state: "upcoming" },
    ],
    evidence: ["09:25 竞价高开 0.4%，未超过追价上限", "当前已回踩至 S1 附近", "确认数量不足，不推送买点"],
    notified: "09:25 竞价摘要已送达，暂无买点推送",
    spark: [15.42, 15.38, 15.4, 15.32, 15.35, 15.28, 15.22, 15.19, 15.24, 15.21, 15.27, 15.26],
  },
  {
    code: "002343",
    name: "慈文传媒",
    sources: ["journal"],
    pool: "wait",
    price: 8.64,
    change: 0.23,
    status: "继续等待",
    nextAction: "等待回踩 8.52～8.58",
    reason: "现价距离买入区间上沿较远，不追涨，等待更好的盈亏比。",
    levels: [
      { label: "买入区间", value: "8.52～8.58" },
      { label: "当前距离", value: "+0.70%" },
      { label: "失效位置", value: "8.36" },
    ],
    steps: [
      { label: "等待价格回归", price: "8.52～8.58", condition: "进入区间后再看站稳确认", state: "current" },
      { label: "第一批建仓", price: "尚未触发", condition: "进入区间不等于直接买入", state: "upcoming" },
      { label: "后续建仓", price: "尚未生成", condition: "第一批完成后动态计算", state: "upcoming" },
    ],
    evidence: ["现价仍高于买入区间上沿", "竞价量能温和，没有急需追价的信号", "等待价格与确认条件同时满足"],
    notified: "09:25 竞价摘要已送达，暂无买点推送",
    spark: [8.58, 8.6, 8.59, 8.62, 8.61, 8.66, 8.63, 8.65, 8.62, 8.67, 8.65, 8.64],
  },
  {
    code: "002578",
    name: "闽发铝业",
    sources: ["journal"],
    pool: "avoid",
    price: 3.92,
    change: -4.15,
    status: "暂不考虑",
    nextAction: "不买入，等待重新站回 4.06",
    reason: "S2 3.98 已失守且放量下行，昨日观察逻辑暂时失效。",
    levels: [
      { label: "原支撑 S2", value: "3.98" },
      { label: "修复位置", value: "4.06" },
      { label: "今日跌幅", value: "-4.15%" },
    ],
    steps: [
      { label: "暂停买入", price: "当前", condition: "支撑失效，原建仓节点全部停用", state: "done" },
      { label: "重新评估", price: "站回 4.06", condition: "价格修复后仍需重新确认", state: "upcoming" },
      { label: "返回等待区", price: "待确认", condition: "修复不代表自动买入", state: "upcoming" },
    ],
    evidence: ["S2 支撑已经破位", "下跌过程中成交量放大", "未持仓，因此不会出现卖出提示"],
    notified: "分类变化不推送，今日无交易提醒",
    spark: [4.12, 4.1, 4.08, 4.06, 4.02, 3.99, 3.96, 3.98, 3.94, 3.95, 3.91, 3.92],
  },
  {
    code: "002931",
    name: "锋龙股份",
    sources: ["journal"],
    pool: "pending",
    price: null,
    change: null,
    status: "数据待确认",
    nextAction: "保留观察，等待日 K 与竞价数据",
    reason: "T 日不复权日 K 尚未通过校验，禁止自动生成交易信号。",
    levels: [
      { label: "现价", value: "暂无" },
      { label: "日 K 校验", value: "待完成" },
      { label: "竞价数据", value: "部分缺失" },
    ],
    steps: [
      { label: "校验数据", price: "进行中", condition: "等待日 K 与实时行情恢复", state: "current" },
      { label: "生成操作节点", price: "尚未生成", condition: "数据完整后重新计算", state: "upcoming" },
      { label: "返回观察池", price: "待确认", condition: "只恢复分类，不直接推送买点", state: "upcoming" },
    ],
    evidence: ["股票仍保留在盯盘范围内", "缺少的数据不会被 0 或昨日价格替代", "恢复前不会出现买入或卖出提示"],
    notified: "09:25 竞价摘要标记数据缺失，未推送交易信号",
    spark: [],
  },
];

function money(value: number | null) {
  return value == null ? "—" : value.toFixed(2);
}

function matchesView(stock: Stock, pool: PoolId | "all", filter: Filter, handled: Set<string>) {
  if (pool !== "all" && stock.pool !== pool) return false;
  if (filter === "all") return true;
  if (filter === "actions") return Boolean(stock.action && !handled.has(stock.code));
  return stock.sources.includes(filter);
}

function Sparkline({ values, tone = "accent" }: { values: number[]; tone?: "accent" | "up" | "down" }) {
  if (values.length < 2) {
    return (
      <div className="grid h-28 place-items-center rounded-md bg-[var(--color-surface2)] text-xs text-[var(--color-ink-faint)]">
        行情恢复后显示价格路径
      </div>
    );
  }
  const min = Math.min(...values);
  const max = Math.max(...values);
  const range = max - min || 1;
  const points = values
    .map((value, index) => `${(index / (values.length - 1)) * 360},${84 - ((value - min) / range) * 66}`)
    .join(" ");
  const color = tone === "up" ? "var(--color-up)" : tone === "down" ? "var(--color-down)" : "var(--color-accent)";
  return (
    <svg viewBox="0 0 360 96" className="h-28 w-full" role="img" aria-label="模拟分时价格路径">
      <line x1="0" y1="18" x2="360" y2="18" stroke="var(--color-line-soft)" strokeDasharray="4 5" />
      <line x1="0" y1="84" x2="360" y2="84" stroke="var(--color-line-soft)" strokeDasharray="4 5" />
      <polyline points={points} fill="none" stroke={color} strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" />
      <circle cx="360" cy={84 - ((values[values.length - 1] - min) / range) * 66} r="4" fill={color} />
      <text x="4" y="13" fill="var(--color-ink-faint)" fontSize="10">{max.toFixed(2)}</text>
      <text x="4" y="94" fill="var(--color-ink-faint)" fontSize="10">{min.toFixed(2)}</text>
    </svg>
  );
}

function SourceTags({ sources }: { sources: Source[] }) {
  return (
    <span className="flex flex-wrap gap-1">
      {sources.map((source) => (
        <span
          key={source}
          className={`rounded px-1.5 py-0.5 text-[10px] leading-4 ${
            source === "holding"
              ? "bg-[var(--color-accent-soft)] text-[var(--color-accent-strong)]"
              : "bg-[var(--color-surface2)] text-[var(--color-ink-faint)]"
          }`}
        >
          {SOURCE_LABEL[source]}
        </span>
      ))}
    </span>
  );
}

export default function AlertsDashboardDemo() {
  const [stocks, setStocks] = useState(INITIAL_STOCKS);
  const [selectedPool, setSelectedPool] = useState<PoolId | "all">("all");
  const [filter, setFilter] = useState<Filter>("all");
  const [selectedCode, setSelectedCode] = useState("000678");
  const [handled, setHandled] = useState<Set<string>>(new Set());
  const [muted, setMuted] = useState<Set<string>>(new Set());
  const [syncing, setSyncing] = useState(false);
  const [message, setMessage] = useState("");
  const [addOpen, setAddOpen] = useState(false);
  const [pickedStock, setPickedStock] = useState({ code: "", name: "" });
  const [formError, setFormError] = useState("");
  const detailRef = useRef<HTMLElement>(null);

  const pendingActions = stocks.filter((stock) => stock.action && !handled.has(stock.code));
  const visibleStocks = useMemo(
    () => stocks.filter((stock) => matchesView(stock, selectedPool, filter, handled)),
    [filter, handled, selectedPool, stocks],
  );
  const selected = stocks.find((stock) => stock.code === selectedCode) ?? visibleStocks[0] ?? stocks[0];

  function selectStock(code: string, scrollOnMobile = false) {
    setSelectedCode(code);
    if (scrollOnMobile && window.innerWidth < 1280) {
      window.setTimeout(() => detailRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }), 50);
    }
  }

  function choosePool(pool: PoolId | "all") {
    setSelectedPool(pool);
    const next = stocks.find((stock) => matchesView(stock, pool, filter, handled));
    if (next) setSelectedCode(next.code);
  }

  function chooseFilter(nextFilter: Filter) {
    setFilter(nextFilter);
    const next = stocks.find((stock) => matchesView(stock, selectedPool, nextFilter, handled));
    if (next) setSelectedCode(next.code);
  }

  function handleAction(code: string) {
    const nextHandled = new Set(handled).add(code);
    setHandled(nextHandled);
    if (filter === "actions" && selectedCode === code) {
      const next = stocks.find((stock) => matchesView(stock, selectedPool, filter, nextHandled));
      if (next) setSelectedCode(next.code);
    }
    setMessage("已在 Demo 中标记为已处理，没有执行真实交易");
  }

  function syncHoldings() {
    if (syncing) return;
    setSyncing(true);
    setMessage("");
    window.setTimeout(() => {
      setSyncing(false);
      setMessage("已同步 2 只当前持仓（Demo），未发送 Bark");
    }, 700);
  }

  function pickStock(code: string, hit?: Hit) {
    setFormError("");
    setPickedStock({ code, name: hit?.name || "" });
  }

  function addStock(event: React.FormEvent) {
    event.preventDefault();
    const code = pickedStock.code.trim();
    const name = pickedStock.name.trim();
    if (!/^\d{6}$/.test(code)) {
      setFormError("请先选择股票");
      return;
    }
    if (!name) {
      setFormError("请从候选词中选择股票");
      return;
    }
    if (stocks.some((stock) => stock.code === code)) {
      setFormError("这只股票已经在盯盘中");
      return;
    }
    const stock: Stock = {
      code,
      name,
      sources: ["manual"],
      pool: "wait",
      price: 10.26,
      change: 0.59,
      status: "刚刚加入",
      nextAction: "等待系统生成第一个观察节点",
      reason: "手动添加默认进入等待区，不会因为加入列表就直接提示买入。",
      levels: [
        { label: "观察支撑", value: "计算中" },
        { label: "买入区间", value: "计算中" },
        { label: "失效位置", value: "计算中" },
      ],
      steps: [
        { label: "生成观察节点", price: "计算中", condition: "先校验行情与日 K 数据", state: "current" },
        { label: "等待买点", price: "尚未生成", condition: "满足规则后进入待买区", state: "upcoming" },
      ],
      evidence: ["来源为手动添加", "当前未持仓，不会生成卖出提示", "买点需要价格与站稳条件共同确认"],
      notified: "刚刚加入，暂无提醒",
      spark: [10.12, 10.15, 10.13, 10.18, 10.17, 10.2, 10.19, 10.24, 10.22, 10.26],
    };
    setStocks((previous) => [...previous, stock]);
    setSelectedCode(code);
    setSelectedPool("wait");
    setFilter("all");
    setPickedStock({ code: "", name: "" });
    setFormError("");
    setAddOpen(false);
    setMessage(`${name} 已加入等待区（Demo）`);
  }

  function resetDemo() {
    setStocks(INITIAL_STOCKS);
    setSelectedPool("all");
    setFilter("all");
    setSelectedCode("000678");
    setHandled(new Set());
    setMuted(new Set());
    setMessage("Demo 已恢复到 10:26 的盘中情景");
  }

  return (
    <div className="space-y-4">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-semibold text-[var(--color-ink)]">盯盘操作台</h1>
            <span className="rounded border border-[var(--color-gold)]/30 bg-[var(--color-gold-soft)] px-2 py-0.5 text-xs text-[var(--color-gold)]">
              布局 Demo · 模拟数据
            </span>
          </div>
          <p className="mt-1 text-xs text-[var(--color-ink-faint)]">
            11 月 11 日 10:26 · 先看需要处理的动作，再看股票为什么在这里
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={resetDemo}
            title="恢复 Demo 初始状态"
            aria-label="恢复 Demo 初始状态"
            className="grid h-10 w-10 place-items-center rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-soft)] transition-colors hover:text-[var(--color-ink)]"
          >
            <ArrowCounterClockwise size={17} />
          </button>
          <button
            type="button"
            onClick={syncHoldings}
            disabled={syncing}
            className="inline-flex min-h-10 items-center gap-2 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] px-3 text-sm text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-accent)]/50 hover:text-[var(--color-ink)] disabled:opacity-60"
          >
            <ArrowsClockwise size={16} className={syncing ? "animate-spin" : ""} />
            {syncing ? "同步中" : "同步持仓"}
          </button>
          <button
            type="button"
            onClick={() => {
              setAddOpen((open) => !open);
              setFormError("");
            }}
            aria-expanded={addOpen}
            className="inline-flex min-h-10 items-center gap-2 rounded-lg bg-[var(--color-accent)] px-3 text-sm font-medium text-white transition-colors hover:bg-[var(--color-accent-strong)]"
          >
            {addOpen ? <X size={16} /> : <Plus size={16} weight="bold" />}
            {addOpen ? "收起" : "添加股票"}
          </button>
        </div>
      </header>

      {message && (
        <div role="status" className="flex items-center justify-between gap-3 rounded-lg border border-[var(--color-accent)]/25 bg-[var(--color-accent-soft)] px-4 py-2.5 text-xs text-[var(--color-accent-strong)]">
          <span>{message}</span>
          <button type="button" onClick={() => setMessage("")} aria-label="关闭提示" className="shrink-0 p-1">
            <X size={14} />
          </button>
        </div>
      )}

      {addOpen && (
        <form onSubmit={addStock} className="rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] p-4">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-start">
            <div className="min-w-0 flex-1">
              <StockSearch
                onPick={pickStock}
                clearOnPick
                showButton={false}
                placeholder="搜索要加入的股票：代码 / 名称或简写 / 拼音首字母"
              />
              {pickedStock.code && (
                <div className="mt-2.5 flex items-center gap-2 text-xs text-[var(--color-ink-soft)]">
                  已选
                  <span className="font-medium text-[var(--color-ink)]">
                    {pickedStock.name || pickedStock.code}
                  </span>
                  <span className="tnum text-[var(--color-ink-faint)]">{pickedStock.code}</span>
                  <button
                    type="button"
                    onClick={() => setPickedStock({ code: "", name: "" })}
                    aria-label="清除已选股票"
                    className="flex h-5 w-5 items-center justify-center rounded text-[var(--color-ink-faint)] hover:bg-[var(--color-surface2)] hover:text-[var(--color-ink)]"
                  >
                    <X size={11} />
                  </button>
                </div>
              )}
            </div>
            <button type="submit" className="min-h-12 rounded-md bg-[var(--color-accent)] px-4 text-sm font-medium text-white">
              加入等待区
            </button>
          </div>
          {formError && <p role="alert" className="mt-2 text-xs text-[var(--color-up)]">{formError}</p>}
        </form>
      )}

      <section aria-labelledby="actions-title" className="overflow-hidden rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)]">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--color-line-soft)] px-4 py-3">
          <div className="flex items-center gap-2">
            <BellRinging size={18} className="text-[var(--color-up)]" />
            <h2 id="actions-title" className="text-sm font-semibold text-[var(--color-ink)]">现在需要处理</h2>
            <span className="tnum text-xs text-[var(--color-up)]">{pendingActions.length} 项</span>
          </div>
          <span className="text-xs text-[var(--color-ink-faint)]">09:25 竞价已汇总 · 操作提醒已推送 Bark</span>
        </div>
        {pendingActions.length === 0 ? (
          <div className="flex items-center justify-center gap-2 px-4 py-6 text-sm text-[var(--color-down)]">
            <CheckCircle size={20} />
            当前没有待处理操作，固定池会继续动态监控
          </div>
        ) : (
          <div className="grid md:grid-cols-3 md:divide-x md:divide-[var(--color-line-soft)]">
            {pendingActions.map((stock) => (
              <article key={stock.code} className="flex border-t border-[var(--color-line-soft)] first:border-t-0 md:border-t-0">
                <button
                  type="button"
                  onClick={() => selectStock(stock.code, true)}
                  className="min-w-0 flex-1 px-4 py-3 text-left transition-colors hover:bg-[var(--color-surface2)]/60"
                >
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                    <span className="font-medium text-[var(--color-ink)]">{stock.name}</span>
                    <span className="text-xs font-medium text-[var(--color-up)]">{stock.action!.label}</span>
                    <span className="tnum ml-auto text-[10px] text-[var(--color-ink-faint)]">{stock.action!.time}</span>
                  </div>
                  <div className="tnum mt-2 text-lg font-semibold text-[var(--color-ink)]">{stock.action!.price}</div>
                  <p className="mt-1 text-xs leading-5 text-[var(--color-ink-faint)]">{stock.action!.detail}</p>
                </button>
                <button
                  type="button"
                  onClick={() => handleAction(stock.code)}
                  title={`标记 ${stock.name} 提醒为已处理`}
                  aria-label={`标记 ${stock.name} 提醒为已处理`}
                  className="m-3 ml-0 grid h-8 w-8 shrink-0 place-items-center self-start rounded-md border border-[var(--color-line)] text-[var(--color-ink-faint)] transition-colors hover:border-[var(--color-down)]/40 hover:text-[var(--color-down)]"
                >
                  <Check size={15} weight="bold" />
                </button>
              </article>
            ))}
          </div>
        )}
      </section>

      <section aria-label="固定股票池" className="grid grid-cols-2 overflow-hidden rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] sm:grid-cols-3 xl:grid-cols-5">
        {POOLS.map(({ id, label, description, icon: Icon }) => {
          const count = stocks.filter((stock) => stock.pool === id).length;
          const active = selectedPool === id;
          return (
            <button
              key={id}
              type="button"
              aria-pressed={active}
              onClick={() => choosePool(active ? "all" : id)}
              className={`relative min-w-0 border-b border-r border-[var(--color-line-soft)] px-3 py-3 text-left transition-colors last:border-r-0 sm:nth-[3n]:border-r-0 xl:border-b-0 xl:nth-[3n]:border-r ${
                active ? "bg-[var(--color-accent-soft)]" : "hover:bg-[var(--color-surface2)]/60"
              }`}
            >
              <div className="flex items-center gap-2">
                <Icon size={17} className={active ? "text-[var(--color-accent-strong)]" : "text-[var(--color-ink-faint)]"} />
                <span className={`truncate text-sm font-medium ${active ? "text-[var(--color-accent-strong)]" : "text-[var(--color-ink)]"}`}>{label}</span>
                <span className="tnum ml-auto text-sm font-semibold text-[var(--color-ink)]">{count}</span>
              </div>
              <p className="mt-1 truncate pl-6 text-[10px] text-[var(--color-ink-faint)]">{description}</p>
            </button>
          );
        })}
      </section>

      <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1.45fr)_minmax(340px,.85fr)]">
        <section aria-labelledby="stock-list-title" className="min-w-0 overflow-hidden rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)]">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--color-line-soft)] px-4 py-3">
            <div>
              <h2 id="stock-list-title" className="text-sm font-semibold text-[var(--color-ink)]">
                {selectedPool === "all" ? "全部股票" : POOLS.find((pool) => pool.id === selectedPool)?.label}
                <span className="tnum ml-2 text-xs font-normal text-[var(--color-ink-faint)]">{visibleStocks.length} 只</span>
              </h2>
              <p className="mt-0.5 text-[10px] text-[var(--color-ink-faint)]">再点一次当前池可返回全部</p>
            </div>
            <button
              type="button"
              onClick={() => choosePool("all")}
              className={`text-xs ${selectedPool === "all" ? "font-medium text-[var(--color-accent-strong)]" : "text-[var(--color-ink-faint)] hover:text-[var(--color-ink)]"}`}
            >
              查看全部
            </button>
          </div>
          <div className="border-b border-[var(--color-line-soft)] p-3">
            <Tabs
              active={filter}
              onChange={(value) => chooseFilter(value as Filter)}
              tabs={[
                { key: "all", label: "全部" },
                { key: "actions", label: `待处理 ${pendingActions.length}` },
                { key: "holding", label: "持仓" },
                { key: "journal", label: "日报" },
                { key: "manual", label: "手动" },
              ]}
            />
          </div>
          {visibleStocks.length === 0 ? (
            <EmptyState label="这个组合下暂时没有股票。固定池仍会保留，符合条件的股票会自动进入。" />
          ) : (
            <div>
              {visibleStocks.map((stock) => {
                const active = selected.code === stock.code;
                return (
                  <button
                    key={stock.code}
                    type="button"
                    onClick={() => selectStock(stock.code, true)}
                    className={`grid w-full grid-cols-[minmax(0,1fr)_auto] items-center gap-3 border-t border-[var(--color-line-soft)] px-4 py-3 text-left transition-colors first:border-t-0 md:grid-cols-[minmax(150px,1fr)_92px_minmax(132px,.8fr)_minmax(170px,1.2fr)_16px] ${
                      active ? "bg-[var(--color-accent-soft)]/70" : "hover:bg-[var(--color-surface2)]/50"
                    }`}
                  >
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium text-[var(--color-ink)]">{stock.name}</span>
                        <span className="tnum text-[10px] text-[var(--color-ink-faint)]">{stock.code}</span>
                      </div>
                      <div className="mt-1"><SourceTags sources={stock.sources} /></div>
                    </div>
                    <div className="text-right md:text-left">
                      <div className="tnum text-sm font-semibold text-[var(--color-ink)]">{money(stock.price)}</div>
                      <div className={`tnum mt-0.5 text-xs ${dirColor(stock.change)}`}>{fmtPct(stock.change, 2)}</div>
                    </div>
                    <div className="col-span-2 md:col-span-1">
                      <span className={`inline-flex rounded border px-2 py-0.5 text-xs ${
                        stock.pool === "avoid"
                          ? "border-[var(--color-line)] text-[var(--color-ink-faint)]"
                          : stock.pool === "pending"
                            ? "border-[var(--color-gold)]/30 text-[var(--color-gold)]"
                            : stock.pool === "wait"
                              ? "border-[var(--color-line)] text-[var(--color-ink-soft)]"
                              : "border-[var(--color-up)]/25 bg-[var(--color-up-soft)]/60 text-[var(--color-up)]"
                      }`}
                      >
                        {stock.status}
                      </span>
                    </div>
                    <p className="col-span-2 min-w-0 text-xs leading-5 text-[var(--color-ink-soft)] md:col-span-1">{stock.nextAction}</p>
                    <CaretRight size={14} className="col-span-2 hidden text-[var(--color-ink-faint)] md:col-span-1 md:block" />
                  </button>
                );
              })}
            </div>
          )}
        </section>

        <aside ref={detailRef} aria-labelledby="detail-title" className="min-w-0 scroll-mt-24 overflow-hidden rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)]">
          <div className="flex items-start justify-between gap-3 border-b border-[var(--color-line-soft)] px-4 py-4">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h2 id="detail-title" className="text-base font-semibold text-[var(--color-ink)]">{selected.name}</h2>
                <span className="tnum text-xs text-[var(--color-ink-faint)]">{selected.code}</span>
              </div>
              <div className="mt-2"><SourceTags sources={selected.sources} /></div>
            </div>
            <div className="shrink-0 text-right">
              <div className="tnum text-xl font-semibold text-[var(--color-ink)]">{money(selected.price)}</div>
              <div className={`tnum text-xs ${dirColor(selected.change)}`}>{fmtPct(selected.change, 2)}</div>
            </div>
          </div>

          <div className="border-b border-[var(--color-line-soft)] bg-[var(--color-surface2)]/50 px-4 py-4">
            <div className="flex items-center justify-between gap-3">
              <span className="text-xs font-medium text-[var(--color-up)]">{selected.status}</span>
              <span className="text-[10px] text-[var(--color-ink-faint)]">{POOLS.find((pool) => pool.id === selected.pool)?.label}</span>
            </div>
            <p className="mt-2 text-sm font-medium leading-6 text-[var(--color-ink)]">{selected.nextAction}</p>
            <p className="mt-1 text-xs leading-5 text-[var(--color-ink-faint)]">{selected.reason}</p>
          </div>

          <div className="grid grid-cols-3 divide-x divide-[var(--color-line-soft)] border-b border-[var(--color-line-soft)]">
            {selected.levels.map((level) => (
              <div key={level.label} className="min-w-0 px-2 py-3 text-center sm:px-3">
                <div className="truncate text-[10px] text-[var(--color-ink-faint)]">{level.label}</div>
                <div className="tnum mt-1 truncate text-xs font-medium text-[var(--color-ink)] sm:text-sm">{level.value}</div>
              </div>
            ))}
          </div>

          <div className="border-b border-[var(--color-line-soft)] px-4 py-3">
            <div className="mb-1 flex items-center justify-between text-[10px] text-[var(--color-ink-faint)]">
              <span>模拟分时路径</span>
              <span>09:30 — 10:26</span>
            </div>
            <Sparkline values={selected.spark} tone={selected.change != null && selected.change < 0 ? "down" : "up"} />
          </div>

          <div className="border-b border-[var(--color-line-soft)] px-4 py-4">
            <h3 className="text-xs font-semibold text-[var(--color-ink)]">分批操作节点</h3>
            <div className="mt-3 space-y-0">
              {selected.steps.map((step, index) => (
                <div key={step.label} className="relative grid grid-cols-[18px_minmax(0,1fr)] gap-2 pb-4 last:pb-0">
                  {index < selected.steps.length - 1 && <span className="absolute left-[5px] top-3 h-full w-px bg-[var(--color-line)]" />}
                  <span className={`relative mt-1.5 h-[11px] w-[11px] rounded-full border-2 ${
                    step.state === "current"
                      ? "border-[var(--color-up)] bg-[var(--color-up-soft)]"
                      : step.state === "done"
                        ? "border-[var(--color-ink-faint)] bg-[var(--color-surface3)]"
                        : "border-[var(--color-line)] bg-[var(--color-surface)]"
                  }`}
                  />
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                      <span className={`text-xs font-medium ${step.state === "current" ? "text-[var(--color-up)]" : "text-[var(--color-ink-soft)]"}`}>{step.label}</span>
                      <span className="tnum text-xs text-[var(--color-ink)]">{step.price}</span>
                    </div>
                    <p className="mt-1 text-[11px] leading-5 text-[var(--color-ink-faint)]">{step.condition}</p>
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="border-b border-[var(--color-line-soft)] px-4 py-4">
            <h3 className="text-xs font-semibold text-[var(--color-ink)]">判断依据</h3>
            <ul className="mt-2 space-y-1.5">
              {selected.evidence.map((item) => (
                <li key={item} className="flex gap-2 text-[11px] leading-5 text-[var(--color-ink-soft)]">
                  <span className="mt-2 h-1 w-1 shrink-0 rounded-full bg-[var(--color-ink-faint)]" />
                  {item}
                </li>
              ))}
            </ul>
          </div>

          <div className="flex items-start gap-2 px-4 py-3 text-[11px] leading-5 text-[var(--color-ink-faint)]">
            <BellRinging size={15} className="mt-0.5 shrink-0" />
            {muted.has(selected.code) ? "今日交易提醒已静音（Demo），分类仍会继续更新" : selected.notified}
          </div>
          <div className="flex border-t border-[var(--color-line-soft)]">
            <button
              type="button"
              onClick={() => {
                setMuted((previous) => {
                  const next = new Set(previous);
                  if (next.has(selected.code)) next.delete(selected.code);
                  else next.add(selected.code);
                  return next;
                });
                setMessage(muted.has(selected.code) ? "已恢复今日提醒（Demo）" : "已静音今日交易提醒（Demo）");
              }}
              className="inline-flex min-h-11 flex-1 items-center justify-center gap-2 border-r border-[var(--color-line-soft)] text-xs text-[var(--color-ink-soft)] transition-colors hover:bg-[var(--color-surface2)]"
            >
              <BellSlash size={15} />
              {muted.has(selected.code) ? "恢复提醒" : "静音今日"}
            </button>
            <StockLink code={selected.code} name={selected.name} className="inline-flex min-h-11 flex-1 items-center justify-center gap-2 text-xs font-medium text-[var(--color-accent-strong)] transition-colors hover:bg-[var(--color-surface2)]">
              查看详情
              <CaretRight size={14} />
            </StockLink>
          </div>
        </aside>
      </div>

      <p className="text-center text-[10px] leading-5 text-[var(--color-ink-faint)]">
        本页仅演示布局与交互，价格和信号均为模拟数据，不构成投资建议
      </p>
    </div>
  );
}
