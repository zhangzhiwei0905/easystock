import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowClockwise, Warning } from "@phosphor-icons/react";
import { api } from "../api/client";
import type { LadderStock, LadderTier, LimitUpLadder as Ladder } from "../api/client";
import { Card, CardHead, EmptyState, Loading, Stat } from "../components/ui";
import { dirColor, fmtNum, fmtPct, fmtSignedNum } from "../lib/format";
import { isTradingHours } from "../lib/trading";

const REFRESH_MS = 60000;

/* ─── 天梯层级底色：连板越高，红色越重 ───────────────────────────────── */
function tierTint(boards: number): string {
  const pct = Math.min(4 + boards * 4, 26);
  return `color-mix(in srgb, var(--color-up) ${pct}%, transparent)`;
}

/* ─── 单只个股格子 ────────────────────────────────────────────────── */
function StockCell({ stock }: { stock: LadderStock }) {
  return (
    <a
      href={`/stock/${stock.code}`}
      title={`${stock.name} ${stock.code} · 封板资金 ${fmtNum(stock.seal_fund_yi)}亿 · 换手 ${fmtNum(
        stock.turnover_pct
      )}% · 成交 ${fmtNum(stock.amount_yi)}亿${
        stock.broken ? ` · 当日炸板 ${stock.broken_times} 次` : ""
      }`}
      className={`flex min-w-0 flex-col gap-0.5 rounded-lg border px-2 py-1.5 transition-colors hover:border-[var(--color-up)]/45 hover:bg-[var(--color-up-soft)] ${
        stock.broken
          ? "border-dashed border-[var(--color-line)] bg-[var(--color-surface2)]/50"
          : "border-[var(--color-line-soft)] bg-[var(--color-surface2)]"
      }`}
    >
      <span className="flex items-center gap-1">
        {stock.is_yizi ? (
          <span className="rounded border border-[var(--color-up)]/40 bg-[var(--color-up-soft)] px-1 text-[10px] font-medium leading-4 text-[var(--color-up)]">
            一字板
          </span>
        ) : (
          <span className="tnum text-[10px] leading-4 text-[var(--color-ink-soft)]">
            {stock.seal_time || "--:--"}
          </span>
        )}
        {stock.broken && (
          <span
            className="rounded bg-[var(--color-surface3)] px-1 text-[10px] leading-4 text-[var(--color-ink-faint)]"
            title={`当日炸板 ${stock.broken_times} 次`}
          >
            炸{stock.broken_times}
          </span>
        )}
      </span>
      <span className="truncate text-[13px] font-medium leading-5 text-[var(--color-up)]">
        {stock.name}
      </span>
      <span className="truncate text-[10px] leading-4 text-[var(--color-ink-faint)]">
        {stock.industry || "未分类"}
      </span>
    </a>
  );
}

/* ─── 一个连板层级 ────────────────────────────────────────────────── */
function TierRow({ tier }: { tier: LadderTier }) {
  return (
    <div className="flex items-stretch gap-2 border-t border-[var(--color-line-soft)] px-3 py-3 md:gap-3 md:px-4">
      <div
        className="flex w-11 shrink-0 flex-col items-center justify-center rounded-lg border border-[var(--color-up)]/20 md:w-14"
        style={{ background: tierTint(tier.boards) }}
      >
        <span className="text-[13px] font-semibold text-[var(--color-ink)] md:text-sm">
          {tier.label}
        </span>
        <span className="tnum text-[10px] text-[var(--color-ink-faint)]">({tier.count})</span>
      </div>
      <div className="grid min-w-0 flex-1 grid-cols-2 gap-1.5 sm:grid-cols-3 md:grid-cols-5 lg:grid-cols-6 xl:grid-cols-8">
        {tier.stocks.map((s) => (
          <StockCell key={s.code} stock={s} />
        ))}
      </div>
    </div>
  );
}

/* ─── 页面 ───────────────────────────────────────────────────────── */
export default function LimitUpLadderPage() {
  const [data, setData] = useState<Ladder | null>(null);
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  // trading 必须是 state：其它页面在 render 时算一次 isTradingHours() 就够用，但这页
  // 的用途就是盯盘——09:20 打开、什么都不点，那份快照会一直不刷新。这里每 30s 重算
  // 一次开盘状态，开盘瞬间自动切进轮询。
  const [trading, setTrading] = useState(isTradingHours);
  const timer = useRef<number | null>(null);

  useEffect(() => {
    const tick = window.setInterval(() => setTrading(isTradingHours()), 30000);
    return () => window.clearInterval(tick);
  }, []);

  const load = useCallback(async () => {
    try {
      const d = await api.get<Ladder>("/api/limitup/ladder");
      setData(d);
      setUpdatedAt(new Date());
    } catch {
      /* 刷新失败保留旧数据，不把已经看到的盘面换成报错 */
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

  const idx = data?.index;
  const stats = data?.stats;
  const dateLabel = data?.trade_date
    ? `${data.trade_date.slice(5, 7)}月${data.trade_date.slice(8, 10)}日`
    : "";

  return (
    <div className="space-y-5">
      <Card>
        <CardHead
          title={dateLabel ? `${dateLabel} 连板天梯` : "连板天梯"}
          desc="东财涨停股池 · 按连板数分层，时间为最后封板时刻"
          right={
            <div className="flex items-center gap-2">
              {data?.weekday && (
                <span className="hidden rounded-md bg-[var(--color-surface2)] px-2 py-1 text-xs text-[var(--color-ink-soft)] sm:inline">
                  {data.weekday}
                </span>
              )}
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
            </div>
          }
        />

        {idx && (
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 border-t border-[var(--color-line-soft)] px-5 py-3">
            <span className="text-xs text-[var(--color-ink-faint)]">{idx.name}</span>
            <span className={`tnum text-lg font-semibold ${dirColor(idx.change_pct)}`}>
              {fmtNum(idx.price)}
            </span>
            <span className={`tnum text-sm ${dirColor(idx.change_pct)}`}>
              {fmtPct(idx.change_pct)}
            </span>
            <span className={`tnum text-sm ${dirColor(idx.change_pct)}`}>
              {fmtSignedNum(idx.change_amt)}
            </span>
          </div>
        )}

        {stats && (
          <div className="grid grid-cols-2 divide-x divide-y divide-[var(--color-line-soft)] border-t border-[var(--color-line-soft)] sm:grid-cols-3 lg:grid-cols-5">
            <Stat label="涨停" value={stats.limit_up} valueClass="text-[var(--color-up)]" />
            <Stat label="连板" value={stats.consecutive} valueClass="text-[var(--color-up)]" />
            <Stat label="炸板" value={stats.broken} />
            <Stat label="跌停" value={stats.limit_down} valueClass="text-[var(--color-down)]" />
            <Stat
              label="封板率"
              value={stats.seal_rate === null ? "-" : `${fmtNum(stats.seal_rate, 1)}%`}
              sub="收盘封住 / 当日曾涨停"
            />
          </div>
        )}

        {data && data.industries.length > 0 && (
          <div className="flex flex-wrap gap-1.5 border-t border-[var(--color-line-soft)] px-5 py-3">
            <span className="py-1 text-xs text-[var(--color-ink-faint)]">首板行业</span>
            {data.industries.map((i) => (
              <span
                key={i.name}
                className="rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] px-2.5 py-1 text-xs text-[var(--color-ink-soft)]"
              >
                {i.name}
                <span className="tnum ml-1 text-[var(--color-ink-faint)]">({i.count})</span>
              </span>
            ))}
          </div>
        )}
      </Card>

      {data && data.trade_date && !data.is_today && (
        <div className="flex items-center gap-2 rounded-lg border border-[var(--color-gold)]/30 bg-[color-mix(in_srgb,var(--color-gold)_10%,transparent)] px-4 py-3 text-sm text-[var(--color-gold)]">
          <Warning size={16} weight="bold" />
          今日暂无封板数据，展示的是最近交易日 {data.trade_date} 的收盘天梯
        </div>
      )}

      <Card>
        {!data ? (
          <Loading label="正在拉取涨停股池" />
        ) : data.tiers.length === 0 ? (
          <EmptyState label="暂无涨停数据（盘前或数据源暂时不可用）" />
        ) : (
          <>
            {data.tiers.map((t) => (
              <TierRow key={t.boards} tier={t} />
            ))}
            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--color-line-soft)] px-5 py-2.5 text-xs text-[var(--color-ink-faint)]">
              <span>
                一字板 = 竞价封板且全天未炸 · 炸N = 当日开板 N 次 · 内容来自网络整理，不构成投资建议
              </span>
              {updatedAt && (
                <span className="tnum flex items-center gap-1.5">
                  <ArrowClockwise size={12} />
                  更新 {updatedAt.toLocaleTimeString("zh-CN")}
                </span>
              )}
            </div>
          </>
        )}
      </Card>
    </div>
  );
}
