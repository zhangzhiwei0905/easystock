import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "../api/client";
import { useFetch } from "../lib/useFetch";
import { isTradingHours } from "../lib/trading";
import { dirBg, dirColor, fmtNum, fmtPct, fmtSignedNum, fmtWan } from "../lib/format";
import { Card, CardHead, ErrorBox, Loading, Pill, SkeletonRows, Tabs } from "../components/ui";
import StockLink from "../components/StockLink";
import {
  SectorAvgChart,
  StockChangeChart,
  type SectorAvgRow,
  type StockChangeRow,
} from "../components/charts/SectorChangeChart";

// 交易时段 5 秒刷一次（用户要求）；收盘后降到 60 秒，保留收盘快照的补齐能力
const REFRESH_TRADING_MS = 5000;
const REFRESH_CLOSED_MS = 60000;

interface LeaderStock {
  code: string;
  name: string;
  note: string;
  board: string;
  price_limit: number;
}

interface LeaderSector {
  key: string;
  name: string;
  desc: string;
  stocks: LeaderStock[];
}

interface LeaderQuote {
  name: string;
  price: number;
  change_amt: number;
  change_pct: number;
  amount_wan: number;
  turnover_pct: number;
  limit_up: number;
  limit_down: number;
  quote_time?: string;
}

interface LeadersResp {
  sectors: LeaderSector[];
}

interface QuotesResp {
  quotes: Record<string, LeaderQuote>;
}

function atLimit(quote: LeaderQuote): "up" | "down" | null {
  if (quote.limit_up > 0 && Math.abs(quote.price - quote.limit_up) < 0.005) return "up";
  if (quote.limit_down > 0 && Math.abs(quote.price - quote.limit_down) < 0.005) return "down";
  return null;
}

/** 上市板徽标：创业板/科创板标色突出（20% 涨跌幅），主板弱化 */
function BoardBadge({ stock }: { stock: LeaderStock }) {
  if (stock.board === "主板") {
    return <span className="text-[10px] text-[var(--color-ink-faint)]">主板</span>;
  }
  const tone = stock.board === "创业板" ? "accent" : "gold";
  return (
    <Pill tone={tone}>
      <span className="text-[10px] leading-4">{stock.board}·{stock.price_limit}%</span>
    </Pill>
  );
}

function StockCell({ stock, quote }: { stock: LeaderStock; quote?: LeaderQuote }) {
  const limit = quote ? atLimit(quote) : null;
  return (
    <div className="min-w-0">
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="font-medium text-[var(--color-ink)]">{stock.name}</span>
        <BoardBadge stock={stock} />
        {limit === "up" && <Pill tone="up"><span className="text-[10px] leading-4">涨停</span></Pill>}
        {limit === "down" && <Pill tone="down"><span className="text-[10px] leading-4">跌停</span></Pill>}
      </div>
      <div className="tnum mt-0.5 text-xs text-[var(--color-ink-faint)]">
        {stock.code}
        <span className="mx-1.5 text-[var(--color-line)]">|</span>
        <span className="text-[var(--color-ink-faint)]">{stock.note}</span>
      </div>
    </div>
  );
}

/** 板块内个股按涨跌幅降序（无行情的排尾） */
function sortSectorStocks(sector: LeaderSector, quotes: Record<string, LeaderQuote>) {
  const withQuote = sector.stocks.filter((s) => quotes[s.code]);
  const missing = sector.stocks.filter((s) => !quotes[s.code]);
  withQuote.sort((a, b) => (quotes[b.code]?.change_pct ?? 0) - (quotes[a.code]?.change_pct ?? 0));
  return [...withQuote, ...missing];
}

/** 板块汇总：均值涨跌与涨跌家数 */
function sectorSummary(sector: LeaderSector, quotes: Record<string, LeaderQuote>) {
  const quoted = sector.stocks.filter((s) => quotes[s.code]);
  const avg = quoted.length
    ? quoted.reduce((sum, s) => sum + (quotes[s.code]?.change_pct ?? 0), 0) / quoted.length
    : null;
  return {
    avg,
    upCount: quoted.filter((s) => (quotes[s.code]?.change_pct ?? 0) > 0).length,
    downCount: quoted.filter((s) => (quotes[s.code]?.change_pct ?? 0) < 0).length,
  };
}

function SectorSummaryRight({ sector, quotes }: {
  sector: LeaderSector;
  quotes: Record<string, LeaderQuote>;
}) {
  const { avg, upCount, downCount } = sectorSummary(sector, quotes);
  return (
    <div className="flex items-center gap-2">
      {avg != null ? (
        <Pill tone={avg > 0 ? "up" : avg < 0 ? "down" : "default"}>
          均值 {fmtPct(avg)}
        </Pill>
      ) : (
        <Pill>均值 —</Pill>
      )}
      <span className="tnum text-xs text-[var(--color-ink-faint)]">
        涨{upCount}/跌{downCount}
      </span>
    </div>
  );
}

function SectorCard({
  sector,
  quotes,
}: {
  sector: LeaderSector;
  quotes: Record<string, LeaderQuote>;
}) {
  const rows = sortSectorStocks(sector, quotes);

  return (
    <Card>
      <CardHead
        title={sector.name}
        desc={sector.desc}
        right={<SectorSummaryRight sector={sector} quotes={quotes} />}
      />
      <div>
          {/* 桌面表格 */}
          <div className="hidden overflow-x-auto md:block">
            <table className="w-full text-sm">
              <thead>
                <tr className="bg-[var(--color-surface2)]/55 text-[11px] font-medium text-[var(--color-ink-faint)]">
                  <th className="px-4 py-2.5 text-left font-normal">股票</th>
                  <th className="px-4 py-2.5 text-right font-normal">现价</th>
                  <th className="px-4 py-2.5 text-right font-normal">涨跌额</th>
                  <th className="px-4 py-2.5 text-right font-normal">涨跌幅</th>
                  <th className="px-4 py-2.5 text-right font-normal">成交额</th>
                  <th className="px-4 py-2.5 text-right font-normal">换手率</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--color-line-soft)]">
                {rows.map((s) => {
                  const q = quotes[s.code];
                  return (
                    <tr key={s.code} className="hover:bg-[var(--color-surface2)]/40">
                      <td className="px-4 py-2.5">
                        <StockLink code={s.code} name={s.name} className="block rounded focus-visible:outline-2">
                          <StockCell stock={s} quote={q} />
                        </StockLink>
                      </td>
                      <td className={`tnum px-4 py-2.5 text-right font-semibold ${dirColor(q?.change_pct)}`}>
                        {q ? fmtNum(q.price) : "—"}
                      </td>
                      <td className={`tnum px-4 py-2.5 text-right ${dirColor(q?.change_pct)}`}>
                        {q ? fmtSignedNum(q.change_amt) : "—"}
                      </td>
                      <td className="px-4 py-2.5 text-right">
                        {q ? (
                          <span className={`tnum inline-block rounded px-1.5 py-0.5 font-semibold ${dirBg(q.change_pct)} ${dirColor(q.change_pct)}`}>
                            {fmtPct(q.change_pct)}
                          </span>
                        ) : "—"}
                      </td>
                      <td className="tnum px-4 py-2.5 text-right text-[var(--color-ink-soft)]">
                        {q?.amount_wan ? fmtWan(q.amount_wan) : "—"}
                      </td>
                      <td className="tnum px-4 py-2.5 text-right text-[var(--color-ink-soft)]">
                        {q?.turnover_pct ? `${fmtNum(q.turnover_pct)}%` : "—"}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {/* 移动端卡片 */}
          <div className="space-y-2 p-2 md:hidden">
            {rows.map((s) => {
              const q = quotes[s.code];
              return (
                <StockLink
                  key={s.code}
                  code={s.code}
                  name={s.name}
                  className="block rounded-lg border border-[var(--color-line-soft)] bg-[var(--color-surface)] p-3"
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0 flex-1">
                      <StockCell stock={s} quote={q} />
                    </div>
                    <div className={`tnum shrink-0 text-right ${dirColor(q?.change_pct)}`}>
                      <div className="text-lg font-semibold">{q ? fmtNum(q.price) : "—"}</div>
                      <div className="text-sm">{q ? fmtPct(q.change_pct) : ""}</div>
                    </div>
                  </div>
                  {q && (
                    <div className="tnum mt-2 flex justify-between text-xs text-[var(--color-ink-faint)]">
                      <span>{fmtSignedNum(q.change_amt)}</span>
                      <span>{q.amount_wan ? `额 ${fmtWan(q.amount_wan)}` : ""}</span>
                      <span>{q.turnover_pct ? `换 ${fmtNum(q.turnover_pct)}%` : ""}</span>
                    </div>
                  )}
                </StockLink>
              );
            })}
          </div>
      </div>
    </Card>
  );
}

/** 卡片视图：紧凑瓷贴网格，一格一股（手机/大屏扫盘友好） */
function SectorTileCard({
  sector,
  quotes,
}: {
  sector: LeaderSector;
  quotes: Record<string, LeaderQuote>;
}) {
  const rows = sortSectorStocks(sector, quotes);
  return (
    <Card>
      <CardHead
        title={sector.name}
        desc={sector.desc}
        right={<SectorSummaryRight sector={sector} quotes={quotes} />}
      />
      <div className="grid grid-cols-2 gap-2 p-3 sm:grid-cols-3 lg:grid-cols-4">
        {rows.map((s) => {
          const q = quotes[s.code];
          const limit = q ? atLimit(q) : null;
          return (
            <StockLink
              key={s.code}
              code={s.code}
              name={s.name}
              title={s.note}
              className="rounded-lg border border-[var(--color-line-soft)] bg-[var(--color-surface)] p-2.5 transition-colors hover:border-[var(--color-ink)]/50"
            >
              <div className="flex items-start justify-between gap-1.5">
                <span className="min-w-0 truncate text-sm font-medium text-[var(--color-ink)]">
                  {s.name}
                </span>
                <BoardBadge stock={s} />
              </div>
              <div className="mt-2 flex items-baseline justify-between gap-2">
                <span className={`tnum text-base font-semibold ${dirColor(q?.change_pct)}`}>
                  {q ? fmtNum(q.price) : "—"}
                </span>
                <span className={`tnum text-sm font-semibold ${dirColor(q?.change_pct)}`}>
                  {q ? fmtPct(q.change_pct) : ""}
                </span>
              </div>
              <div className="tnum mt-1 flex items-center justify-between text-[11px] text-[var(--color-ink-faint)]">
                <span>{q?.amount_wan ? fmtWan(q.amount_wan) : ""}</span>
                <span className="flex items-center gap-1">
                  {limit === "up" && <Pill tone="up"><span className="text-[10px] leading-4">涨停</span></Pill>}
                  {limit === "down" && <Pill tone="down"><span className="text-[10px] leading-4">跌停</span></Pill>}
                  {q?.turnover_pct ? `换${fmtNum(q.turnover_pct)}%` : ""}
                </span>
              </div>
            </StockLink>
          );
        })}
      </div>
    </Card>
  );
}

export default function SectorLeaders() {
  const sectorsState = useFetch<LeadersResp>("/api/sector/leaders", { staleTime: 10 * 60_000 });
  // 展示样式：表格 / 卡片瓷贴 / 图表
  const [view, setView] = useState("table");

  // 实时监控页：trading 门控放 state 定时重估，9:20 打开的页面开盘后能自动开始轮询
  const [trading, setTrading] = useState(isTradingHours);
  useEffect(() => {
    const tick = window.setInterval(() => setTrading(isTradingHours()), 30000);
    return () => window.clearInterval(tick);
  }, []);

  const [quotes, setQuotes] = useState<Record<string, LeaderQuote>>({});
  const [quotesAt, setQuotesAt] = useState<number | null>(null);
  const [quoteError, setQuoteError] = useState<string | null>(null);
  const [loadingQuotes, setLoadingQuotes] = useState(true);

  // 失败的刷新保留旧数据在屏上，只记录错误提示
  const loadQuotes = useCallback(async () => {
    try {
      const d = await api.get<QuotesResp>("/api/sector/leader-quotes");
      setQuotes(d.quotes);
      setQuotesAt(Date.now());
      setQuoteError(null);
    } catch (e) {
      setQuoteError(e instanceof ApiError ? e.message : "行情刷新失败");
    } finally {
      setLoadingQuotes(false);
    }
  }, []);

  useEffect(() => {
    void loadQuotes();
    const ms = trading ? REFRESH_TRADING_MS : REFRESH_CLOSED_MS;
    const id = window.setInterval(() => {
      if (document.visibilityState === "visible") void loadQuotes();
    }, ms);
    const onVisible = () => {
      if (document.visibilityState === "visible") void loadQuotes();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(id);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [trading, loadQuotes]);

  if (sectorsState.loading && !sectorsState.data && !sectorsState.error) {
    return <Loading label="加载板块龙头" />;
  }
  if (!sectorsState.data) {
    return <ErrorBox message={sectorsState.error || "板块清单加载失败"} />;
  }

  const sectors = sectorsState.data.sectors;
  const showSkeletonPlaceholder = loadingQuotes && quotesAt == null;
  const updatedAt = quotesAt
    ? new Date(quotesAt).toLocaleTimeString("zh-CN", { hour12: false })
    : null;

  const avgRows: SectorAvgRow[] = sectors.map((sector) => {
    const { avg, upCount, downCount } = sectorSummary(sector, quotes);
    return { name: sector.name, avg, up: upCount, down: downCount };
  });
  const stockRows: StockChangeRow[] = sectors.flatMap((sector, i) =>
    sector.stocks
      .filter((s) => quotes[s.code])
      .map((s) => {
        const q = quotes[s.code];
        return {
          code: s.code, name: s.name, sector: sector.name, order: i,
          changePct: q.change_pct, price: q.price, changeAmt: q.change_amt,
          amountYi: q.amount_wan ? q.amount_wan / 1e4 : null,
          turnoverPct: q.turnover_pct || null,
        };
      }));

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-medium tracking-[-0.02em] text-[var(--color-ink)]">板块龙头</h1>
          <p className="mt-1 text-xs leading-5 text-[var(--color-ink-faint)]">
            常用热门板块与龙头个股实时涨跌 · 创业板/科创板 ±20%，主板 ±10% · 点击个股查看详情
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {quoteError && quotesAt == null && <Pill tone="up">行情加载失败，稍后自动重试</Pill>}
          {quoteError && quotesAt != null && <Pill tone="up">刷新失败，展示上次数据</Pill>}
          <Pill tone="default">
            <span className="inline-flex items-center gap-1.5">
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  trading ? "animate-pulse bg-[var(--color-up)]" : "bg-[var(--color-ink-faint)]"
                }`}
              />
              {trading ? "交易中 · 5秒刷新" : "已收盘 · 60秒刷新"}
            </span>
          </Pill>
          {updatedAt && (
            <span className="tnum text-xs text-[var(--color-ink-faint)]">更新 {updatedAt}</span>
          )}
        </div>
      </div>

      {showSkeletonPlaceholder ? (
        <Card>
          <CardHead title="实时行情" desc="正在获取龙头股实时涨跌" />
          <SkeletonRows rows={6} />
        </Card>
      ) : (
        <>
          <Tabs
            tabs={[
              { key: "table", label: "表格" },
              { key: "tile", label: "卡片" },
              { key: "chart", label: "图表" },
            ]}
            active={view}
            onChange={setView}
          />
          {view === "table" && (
            <div className="space-y-5">
              {sectors.map((sector) => (
                <SectorCard key={sector.key} sector={sector} quotes={quotes} />
              ))}
            </div>
          )}
          {view === "tile" && (
            <div className="space-y-5">
              {sectors.map((sector) => (
                <SectorTileCard key={sector.key} sector={sector} quotes={quotes} />
              ))}
            </div>
          )}
          {view === "chart" && (
            <div className="space-y-5">
              <Card>
                <CardHead
                  title="板块均值"
                  desc="各板块龙头股平均涨跌幅，红涨绿跌"
                />
                <div className="px-2 pb-3">
                  <SectorAvgChart rows={avgRows} />
                </div>
              </Card>
              <Card>
                <CardHead
                  title="个股涨跌幅"
                  desc="按板块分组、组内按涨跌幅排序；点击柱形查看个股详情"
                />
                <div className="px-2 pb-3">
                  <StockChangeChart rows={stockRows} />
                </div>
              </Card>
            </div>
          )}
        </>
      )}
    </div>
  );
}
