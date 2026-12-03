/** 全站最上方固定大盘行情条，实时展示主要指数点位与涨跌幅，并与个人持仓区彻底分离。 */
import { useCallback, useEffect, useState } from "react";
import { ArrowClockwise } from "@phosphor-icons/react";
import { api } from "../api/client";
import { dirColor, fmtNum, fmtPct, fmtSignedNum } from "../lib/format";
import { isTradingHours } from "../lib/trading";

interface MarketIndex {
  code: string;
  name: string;
  price: number | null;
  change_amt?: number | null;
  change_pct: number | null;
}

interface MarketPulseResp {
  indices: MarketIndex[];
}

export default function GlobalMarketTicker() {
  const [indices, setIndices] = useState<MarketIndex[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState(false);
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  const [trading, setTrading] = useState(isTradingHours);

  useEffect(() => {
    const tick = window.setInterval(() => setTrading(isTradingHours()), 30_000);
    return () => window.clearInterval(tick);
  }, []);

  const fetchPulse = useCallback(async (manual = false) => {
    if (manual) setRefreshing(true);
    try {
      const res = await api.get<MarketPulseResp>("/api/portfolio/market-pulse");
      if (Array.isArray(res?.indices)) {
        setIndices(res.indices);
        setError(false);
        setUpdatedAt(new Date());
      } else {
        setError(true);
      }
    } catch {
      setError(true);
    } finally {
      setLoading(false);
      if (manual) setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void fetchPulse(false);
    const timer = window.setInterval(() => {
      if (trading && document.visibilityState === "visible") {
        void fetchPulse(false);
      }
    }, 15_000);
    const onVisible = () => {
      if (document.visibilityState === "visible" && trading) {
        void fetchPulse(false);
      }
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [trading, fetchPulse]);

  return (
    <div
      role="region"
      aria-label="A股主要指数实时行情"
      className="sticky top-0 z-45 h-10 w-full border-b border-[var(--color-line)] bg-[var(--color-surface2)]/95 backdrop-blur-sm"
    >
      <div className="flex h-full items-center gap-3 px-4 sm:px-6 lg:px-8">
        {/* 左侧状态锚点 */}
        <div className="flex shrink-0 items-center gap-2">
          <span
            className={`h-2 w-2 rounded-full ${
              trading ? "animate-pulse bg-[var(--color-up)]" : "bg-[var(--color-ink-faint)]"
            }`}
            aria-hidden="true"
          />
          <span className="text-xs font-semibold tracking-tight text-[var(--color-ink)]">
            A股大盘
          </span>
          <span className="hidden text-[11px] font-medium text-[var(--color-ink-faint)] sm:inline">
            {trading ? "交易中" : "已收盘"}
          </span>
          <span className="h-3.5 w-px bg-[var(--color-line)]" aria-hidden="true" />
        </div>

        {/* 中间横向指数带 */}
        <div className="flex min-w-0 flex-1 items-center gap-4 overflow-x-auto [-ms-overflow-style:none] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden md:gap-6">
          {loading && indices.length === 0 ? (
            <div className="flex items-center gap-4" aria-label="大盘行情加载中">
              {[0, 1, 2, 3].map((slot) => (
                <div
                  key={slot}
                  className="h-5 w-28 shrink-0 animate-pulse rounded-full bg-[var(--color-surface3)]"
                />
              ))}
            </div>
          ) : indices.length === 0 || (error && indices.length === 0) ? (
            <div className="flex items-center gap-2 text-xs text-[var(--color-ink-faint)]">
              <span>大盘指数暂未同步</span>
              <button
                type="button"
                onClick={() => void fetchPulse(true)}
                className="rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--color-ink)] transition-colors hover:border-[var(--color-ink)]"
              >
                重试
              </button>
            </div>
          ) : (
            indices.map((idx) => {
              const pct = idx.change_pct ?? 0;
              const badgeTone =
                pct > 0
                  ? "bg-[var(--color-up-soft)] text-[var(--color-up)]"
                  : pct < 0
                    ? "bg-[var(--color-down-soft)] text-[var(--color-down)]"
                    : "bg-[var(--color-surface3)] text-[var(--color-flat)]";
              const detailTitle =
                idx.change_amt !== undefined && idx.change_amt !== null
                  ? `${idx.name} ${fmtNum(idx.price)} (${fmtSignedNum(idx.change_amt)} / ${fmtPct(idx.change_pct)})`
                  : `${idx.name} ${fmtNum(idx.price)} (${fmtPct(idx.change_pct)})`;

              return (
                <div
                  key={idx.code}
                  title={detailTitle}
                  className="flex shrink-0 items-center gap-1.5 whitespace-nowrap"
                >
                  <span className="text-xs font-medium text-[var(--color-ink-soft)]">
                    {idx.name}
                  </span>
                  <span className="tnum text-[13px] font-bold tracking-tight text-[var(--color-ink)]">
                    {fmtNum(idx.price)}
                  </span>
                  <span
                    className={`tnum rounded-full px-1.5 py-0.5 text-[11px] font-bold leading-none ${badgeTone}`}
                  >
                    {fmtPct(idx.change_pct)}
                  </span>
                  {idx.change_amt !== undefined && idx.change_amt !== null && (
                    <span
                      className={`tnum hidden text-[11px] font-medium xl:inline ${dirColor(idx.change_pct)}`}
                    >
                      {fmtSignedNum(idx.change_amt)}
                    </span>
                  )}
                </div>
              );
            })
          )}
        </div>

        {/* 右侧更新时间与手动刷新 */}
        <div className="flex shrink-0 items-center gap-2">
          {updatedAt && (
            <span className="tnum hidden text-[11px] text-[var(--color-ink-faint)] md:inline">
              {updatedAt.toLocaleTimeString("zh-CN", {
                hour: "2-digit",
                minute: "2-digit",
                second: "2-digit",
              })}
            </span>
          )}
          <button
            type="button"
            onClick={() => void fetchPulse(true)}
            title="刷新大盘指数"
            aria-label="刷新大盘指数"
            className="grid h-7 w-7 place-items-center rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-soft)] transition-all hover:border-[var(--color-ink)]/45 hover:text-[var(--color-ink)] active:scale-[0.95]"
          >
            <ArrowClockwise size={13} className={refreshing ? "animate-spin" : ""} />
          </button>
        </div>
      </div>
    </div>
  );
}
