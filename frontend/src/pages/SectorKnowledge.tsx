import { useState, useEffect, useRef, useCallback } from "react";
import { MagnifyingGlass, Sparkle, X, ArrowClockwise, ArrowSquareOut } from "@phosphor-icons/react";
import { api, ApiError } from "../api/client";
import { Card, CardHead, Loading, EmptyState, Stat, Tabs } from "../components/ui";
import Markdown from "../components/Markdown";
import AddToGroupButton from "../components/AddToGroupButton";
import StockSearch from "../components/StockSearch";
import { fmtPct, fmtNum, fmtSignedNum, dirColor } from "../lib/format";
import { isTradingHours } from "../lib/trading";
import {
  getSectorHistory,
  addSectorHistory,
  clearSectorHistory,
  getStockHistory,
  addStockHistory,
  clearStockHistory,
  type StockHist,
} from "../lib/history";

type Mode = "sector" | "stock";

interface Industry {
  rank: number;
  name: string;
  change_pct: number;
  leader: string;
}

const MODE_TABS = [
  { key: "sector", label: "板块讲解" },
  { key: "stock", label: "个股分析" },
];

export default function SectorKnowledge() {
  const [mode, setMode] = useState<Mode>("sector");
  const [sectorPick, setSectorPick] = useState("");

  // 行业榜点击：切到板块讲解并触发讲解
  const onPickIndustry = useCallback((name: string) => {
    setMode("sector");
    setSectorPick(name);
  }, []);

  return (
    <div className="space-y-5">
      <Tabs tabs={MODE_TABS} active={mode} onChange={(k) => setMode(k as Mode)} />
      <div className="grid gap-5 lg:grid-cols-3">
        <div className="space-y-5 lg:col-span-2">
          {mode === "sector" ? (
            <SectorPanel pick={sectorPick} />
          ) : (
            <StockPanel />
          )}
        </div>
        <IndustryBoard onPick={onPickIndustry} />
      </div>
    </div>
  );
}

/* ─── 板块讲解（原产业链讲解逻辑）─────────────────────────────────── */
interface ChainResp {
  ok: boolean;
  name?: string;
  chain?: string;
  data_hint?: string;
  error?: string;
}

const SECTOR_SUGGEST = ["光通信", "人形机器人", "固态电池", "算力租赁", "创新药", "半导体设备"];

function SectorPanel({ pick }: { pick: string }) {
  const [input, setInput] = useState("");
  const [name, setName] = useState("");
  const [state, setState] = useState<"idle" | "loading" | "done" | "error">("idle");
  const [chain, setChain] = useState("");
  const [hint, setHint] = useState("");
  const [err, setErr] = useState("");
  const [hist, setHist] = useState<string[]>(getSectorHistory());

  const run = useCallback(async (q: string) => {
    const v = q.trim();
    if (!v) return;
    setName(v);
    setInput(v);
    setState("loading");
    try {
      const r = await api.post<ChainResp>(
        `/api/sector/ai-chain?name=${encodeURIComponent(v)}`
      );
      if (r.ok && r.chain) {
        setChain(r.chain);
        setHint(r.data_hint || "");
        setState("done");
        addSectorHistory(v);
        setHist(getSectorHistory());
      } else {
        setErr(r.error || "生成失败");
        setState("error");
      }
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "生成失败");
      setState("error");
    }
  }, []);

  // 行业榜点击带入
  useEffect(() => {
    if (pick) run(pick);
  }, [pick, run]);

  return (
    <>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          run(input);
        }}
        className="flex gap-2"
      >
        <div className="relative flex-1">
          <MagnifyingGlass
            size={18}
            className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-[var(--color-ink-faint)]"
          />
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="输入板块 / 概念名，如 光通信、人形机器人"
            className="w-full rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] py-3 pl-11 pr-4 text-sm text-[var(--color-ink)] outline-none transition-colors placeholder:text-[var(--color-ink-faint)] focus:border-[var(--color-accent)]"
          />
        </div>
        <button
          type="submit"
          className="flex items-center gap-1.5 rounded-lg bg-[var(--color-accent)] px-5 text-sm font-medium text-white transition-transform active:scale-[0.98]"
        >
          <Sparkle size={15} weight="fill" />
          讲解
        </button>
      </form>

      {hist.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs text-[var(--color-ink-faint)]">最近查询</span>
          {hist.map((s) => (
            <button
              key={s}
              onClick={() => run(s)}
              className={`rounded-lg border px-3 py-1.5 text-sm transition-colors ${
                s === name
                  ? "border-[var(--color-accent)]/50 bg-[var(--color-accent-soft)] text-[var(--color-accent-strong)]"
                  : "border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-soft)] hover:border-[var(--color-accent)] hover:text-[var(--color-ink)]"
              }`}
            >
              {s}
            </button>
          ))}
          <button
            onClick={() => {
              clearSectorHistory();
              setHist([]);
            }}
            title="清空历史"
            className="ml-1 flex items-center gap-1 text-xs text-[var(--color-ink-faint)] transition-colors hover:text-[var(--color-ink-soft)]"
          >
            <X size={12} /> 清空
          </button>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-[var(--color-ink-faint)]">推荐</span>
        {SECTOR_SUGGEST.map((s) => (
          <button
            key={s}
            onClick={() => run(s)}
            className="rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] px-3 py-1.5 text-sm text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-accent)] hover:text-[var(--color-accent-strong)]"
          >
            {s}
          </button>
        ))}
      </div>

      <Card>
        <CardHead
          title={name ? `${name} · 产业链图谱` : "产业链知识图谱"}
          desc="DeepSeek 生成上下游关系 + 概念拆解 + 代表龙头"
        />
        <div className="px-5 pb-5">
          {state === "idle" && (
            <EmptyState label="输入或点选一个板块，AI 帮你把整条产业链讲清楚" />
          )}
          {state === "loading" && <Loading label="AI 梳理产业链中，约需十几秒" />}
          {state === "error" && <p className="text-sm text-[var(--color-up)]">{err}</p>}
          {state === "done" && (
            <>
              {hint && (
                <div className="mb-4 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-4 py-2.5 text-xs text-[var(--color-ink-soft)]">
                  实时数据印证：{hint}
                </div>
              )}
              <Markdown>{chain}</Markdown>
            </>
          )}
        </div>
      </Card>
    </>
  );
}

/* ─── 个股分析 ──────────────────────────────────────────────────── */
interface Level {
  price: number;
  vol: number;
}
interface StockQuote {
  name: string;
  price: number;
  last_close: number;
  open: number;
  high: number;
  low: number;
  change_amt: number;
  change_pct: number;
  pe_ttm: number;
  pb: number;
  mcap_yi: number;
  float_mcap_yi: number;
  turnover_pct: number;
  vol_ratio: number;
  bids: Level[];
  asks: Level[];
}
interface NewsItem {
  title: string;
  content: string;
  time: string;
  source: string;
  url: string;
}
interface StockResp {
  ok: boolean;
  error?: string;
  code?: string;
  name?: string;
  quote?: StockQuote;
  trend?: { chg_5d: number | null; chg_20d: number | null; chg_60d: number | null };
  news?: NewsItem[];
  analysis?: string;
  analysis_error?: string;
}

function StockPanel() {
  const [state, setState] = useState<"idle" | "loading" | "done" | "error">("idle");
  const [data, setData] = useState<StockResp | null>(null);
  const [err, setErr] = useState("");
  const [hist, setHist] = useState<StockHist[]>(getStockHistory());

  async function run(code: string) {
    const v = code.trim();
    if (!v) return;
    setState("loading");
    try {
      const r = await api.post<StockResp>(
        `/api/sector/stock-analysis?code=${encodeURIComponent(v)}`
      );
      if (r.ok && r.quote) {
        setData(r);
        setState("done");
        addStockHistory({ code: r.code || v, name: r.name || v });
        setHist(getStockHistory());
      } else {
        setErr(r.error || "分析失败");
        setState("error");
      }
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "分析失败");
      setState("error");
    }
  }

  return (
    <>
      <StockSearch onPick={run} placeholder="代码 / 名称或简写 / 拼音首字母，如 600519、茅台、gzmt" />

      {hist.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs text-[var(--color-ink-faint)]">最近分析</span>
          {hist.map((s) => (
            <button
              key={s.code}
              onClick={() => run(s.code)}
              className={`rounded-lg border px-3 py-1.5 text-sm transition-colors ${
                data?.code === s.code
                  ? "border-[var(--color-accent)]/50 bg-[var(--color-accent-soft)] text-[var(--color-accent-strong)]"
                  : "border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-soft)] hover:border-[var(--color-accent)] hover:text-[var(--color-ink)]"
              }`}
            >
              {s.name}
            </button>
          ))}
          <button
            onClick={() => {
              clearStockHistory();
              setHist([]);
            }}
            title="清空历史"
            className="ml-1 flex items-center gap-1 text-xs text-[var(--color-ink-faint)] transition-colors hover:text-[var(--color-ink-soft)]"
          >
            <X size={12} /> 清空
          </button>
        </div>
      )}

      {state === "idle" && (
        <Card>
          <div className="px-5 py-5">
            <EmptyState label="输入股票代码或名称，AI 汇总行情、走势、盘口、消息面并给出综合判断" />
          </div>
        </Card>
      )}
      {state === "loading" && (
        <Card>
          <div className="px-5 py-8">
            <Loading label="抓取行情/盘口/新闻并生成综合判断，约需十几秒" />
          </div>
        </Card>
      )}
      {state === "error" && <p className="text-sm text-[var(--color-up)]">{err}</p>}
      {state === "done" && data?.quote && (
        <StockResult data={data} quote={data.quote} />
      )}
    </>
  );
}

function StockResult({ data, quote }: { data: StockResp; quote: StockQuote }) {
  const lc = quote.last_close || 0;
  const priceColor = (p: number) => dirColor(lc ? p - lc : 0);
  const t = data.trend || { chg_5d: null, chg_20d: null, chg_60d: null };

  return (
    <div className="space-y-5">
      {/* 行情概览 */}
      <Card>
        <div className="flex items-end justify-between px-5 pt-5">
          <div>
            <div className="flex items-center gap-2 text-lg font-semibold text-[var(--color-ink)]">
              {data.name}
              <span className="tnum text-sm font-normal text-[var(--color-ink-faint)]">
                {data.code}
              </span>
              {data.code && data.name && <AddToGroupButton code={data.code} name={data.name} />}
            </div>
            <div className="mt-1 text-xs text-[var(--color-ink-faint)]">行情概览 · 腾讯实时</div>
          </div>
          <div className="text-right">
            <div className={`tnum text-2xl font-bold ${dirColor(quote.change_pct)}`}>
              {fmtNum(quote.price)}
            </div>
            <div className={`tnum text-sm ${dirColor(quote.change_pct)}`}>
              {fmtSignedNum(quote.change_amt)}（{fmtPct(quote.change_pct)}）
            </div>
          </div>
        </div>
        <div className="mt-4 grid grid-cols-2 divide-x divide-y divide-[var(--color-line-soft)] border-t border-[var(--color-line-soft)] sm:grid-cols-3 lg:grid-cols-5">
          <Stat label="今开" value={fmtNum(quote.open)} valueClass={priceColor(quote.open)} />
          <Stat label="最高" value={fmtNum(quote.high)} valueClass={priceColor(quote.high)} />
          <Stat label="最低" value={fmtNum(quote.low)} valueClass={priceColor(quote.low)} />
          <Stat label="昨收" value={fmtNum(quote.last_close)} />
          <Stat label="换手率" value={fmtPct(quote.turnover_pct)} />
          <Stat label="PE(TTM)" value={fmtNum(quote.pe_ttm)} />
          <Stat label="PB" value={fmtNum(quote.pb)} />
          <Stat label="总市值" value={`${fmtNum(quote.mcap_yi)}亿`} />
          <Stat label="流通市值" value={`${fmtNum(quote.float_mcap_yi)}亿`} />
          <Stat label="量比" value={fmtNum(quote.vol_ratio)} />
        </div>
      </Card>

      {/* 走势 + 五档盘口 */}
      <div className="grid gap-5 md:grid-cols-2">
        <Card>
          <CardHead title="近期走势" desc="区间涨跌幅（前复权）" />
          <div className="grid grid-cols-3 divide-x divide-[var(--color-line-soft)] border-t border-[var(--color-line-soft)]">
            <Stat label="近5日" value={fmtPct(t.chg_5d)} valueClass={dirColor(t.chg_5d)} />
            <Stat label="近20日" value={fmtPct(t.chg_20d)} valueClass={dirColor(t.chg_20d)} />
            <Stat label="近60日" value={fmtPct(t.chg_60d)} valueClass={dirColor(t.chg_60d)} />
          </div>
        </Card>

        <Card>
          <CardHead title="五档盘口" desc="买卖五档 · 量(手)" />
          <div className="px-5 pb-5 pt-1">
            <Pankou bids={quote.bids} asks={quote.asks} lastClose={lc} />
          </div>
        </Card>
      </div>

      {/* 综合判断 */}
      <Card>
        <CardHead title="综合判断" desc="DeepSeek 基于真实数据梳理 · 不构成投资建议" />
        <div className="px-5 pb-5">
          {data.analysis ? (
            <Markdown>{data.analysis}</Markdown>
          ) : (
            <p className="text-sm text-[var(--color-ink-faint)]">
              {data.analysis_error || "暂无 AI 综合判断"}
            </p>
          )}
        </div>
      </Card>

      {/* 近期消息面 */}
      <Card>
        <CardHead title="近期消息面" desc="东方财富个股新闻" />
        {data.news && data.news.length > 0 ? (
          <ul className="divide-y divide-[var(--color-line-soft)] border-t border-[var(--color-line-soft)]">
            {data.news.map((n, i) => (
              <li key={i} className="px-5 py-3">
                <a
                  href={n.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="group flex items-start gap-2 text-sm text-[var(--color-ink)] transition-colors hover:text-[var(--color-accent-strong)]"
                >
                  <span className="flex-1">{n.title}</span>
                  <ArrowSquareOut
                    size={14}
                    className="mt-0.5 shrink-0 text-[var(--color-ink-faint)] transition-colors group-hover:text-[var(--color-accent-strong)]"
                  />
                </a>
                <div className="mt-1 flex items-center gap-2 text-xs text-[var(--color-ink-faint)]">
                  <span>{n.time}</span>
                  {n.source && <span>· {n.source}</span>}
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <div className="px-5 pb-5">
            <EmptyState label="暂无近期新闻" />
          </div>
        )}
      </Card>
    </div>
  );
}

function Pankou({
  bids,
  asks,
  lastClose,
}: {
  bids: Level[];
  asks: Level[];
  lastClose: number;
}) {
  const color = (p: number) => dirColor(lastClose ? p - lastClose : 0);
  const Row = ({ label, lv }: { label: string; lv: Level }) => (
    <div className="flex items-center justify-between py-1.5 text-sm">
      <span className="w-10 text-[var(--color-ink-faint)]">{label}</span>
      <span className={`tnum flex-1 text-right ${color(lv.price)}`}>
        {lv.price ? fmtNum(lv.price) : "—"}
      </span>
      <span className="tnum w-20 text-right text-[var(--color-ink-soft)]">
        {lv.price ? fmtNum(lv.vol, 0) : "—"}
      </span>
    </div>
  );
  const asksDesc = [...(asks || [])].slice(0, 5).reverse();
  const bidsAsc = (bids || []).slice(0, 5);
  return (
    <div>
      {asksDesc.map((lv, i) => (
        <Row key={`a${i}`} label={`卖${asksDesc.length - i}`} lv={lv} />
      ))}
      <div className="my-1.5 border-t border-dashed border-[var(--color-line)]" />
      {bidsAsc.map((lv, i) => (
        <Row key={`b${i}`} label={`买${i + 1}`} lv={lv} />
      ))}
    </div>
  );
}

/* ─── 行业涨幅榜（侧栏，保持原逻辑）───────────────────────────────── */
const REFRESH_MS = 60000;

function IndustryBoard({ onPick }: { onPick: (name: string) => void }) {
  const [top, setTop] = useState<Industry[] | null>(null);
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  const trading = isTradingHours();
  const timer = useRef<number | null>(null);

  const load = useCallback(async () => {
    try {
      const d = await api.get<{ top: Industry[] }>("/api/sector/industries");
      setTop(d.top || []);
      setUpdatedAt(new Date());
    } catch {
      /* 保留旧数据 */
    }
  }, []);

  useEffect(() => {
    load();
    if (trading) {
      timer.current = window.setInterval(load, REFRESH_MS);
      return () => {
        if (timer.current) window.clearInterval(timer.current);
      };
    }
  }, [load, trading]);

  return (
    <Card className="h-fit lg:sticky lg:top-20">
      <CardHead
        title="行业涨幅榜"
        desc="东财行业板块 · 点击讲解该行业"
        right={
          <span
            className={`inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-xs ${
              trading
                ? "bg-[var(--color-up)]/12 text-[var(--color-up)]"
                : "bg-[var(--color-surface2)] text-[var(--color-ink-faint)]"
            }`}
          >
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                trading ? "bg-[var(--color-up)]" : "bg-[var(--color-ink-faint)]"
              }`}
            />
            {trading ? "60秒刷新" : "已收盘"}
          </span>
        }
      />
      {!top ? (
        <Loading />
      ) : (
        <>
          <ul className="divide-y divide-[var(--color-line-soft)] border-t border-[var(--color-line-soft)]">
            {top.slice(0, 12).map((r) => (
              <li
                key={r.name}
                className="flex cursor-pointer items-center justify-between px-5 py-2.5 transition-colors hover:bg-[var(--color-surface2)]"
                onClick={() => onPick(r.name)}
              >
                <div className="min-w-0">
                  <div className="truncate text-sm text-[var(--color-ink)]">{r.name}</div>
                  <div className="truncate text-xs text-[var(--color-ink-faint)]">
                    领涨 {r.leader}
                  </div>
                </div>
                <span className={`tnum text-sm ${dirColor(r.change_pct)}`}>
                  {fmtPct(r.change_pct)}
                </span>
              </li>
            ))}
          </ul>
          {updatedAt && (
            <div className="flex items-center justify-end gap-1.5 px-5 py-2 text-xs text-[var(--color-ink-faint)]">
              <ArrowClockwise size={12} />
              更新 {updatedAt.toLocaleTimeString("zh-CN")}
            </div>
          )}
        </>
      )}
    </Card>
  );
}
