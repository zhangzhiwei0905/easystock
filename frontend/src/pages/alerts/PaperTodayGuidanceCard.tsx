import { useMemo } from "react";
import { ArrowRight, Check, Notebook } from "@phosphor-icons/react";
import { Link } from "react-router-dom";
import StockLink from "../../components/StockLink";
import { Pill } from "../../components/ui";
import { dirColor, fmtNum } from "../../lib/format";
import {
  formatPaperTime,
  mergeGuidanceTrades,
  paperActionMeta,
  usePaperNotifications,
} from "../../lib/paperNotifications";

/** 盯盘页专用今日模拟动作指导卡：即使已点“知道了”，当日成交仍保留作参考。 */
export function PaperTodayGuidanceCard() {
  const {
    date,
    lastSeenTradeId,
    unreadCount,
    unreadTrades,
    todayTrades,
    acking,
    ack,
  } = usePaperNotifications();

  const items = useMemo(
    () => mergeGuidanceTrades(todayTrades, unreadTrades),
    [todayTrades, unreadTrades],
  );

  if (items.length === 0) return null;

  return (
    <section
      aria-label="模拟操盘今日动作"
      className="rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] p-3.5 shadow-[var(--shadow-card)] sm:p-4"
    >
      <div className="flex flex-wrap items-start justify-between gap-2.5">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5 text-sm font-semibold text-[var(--color-ink)]">
              <Notebook size={16} className="text-[var(--color-gold)]" aria-hidden="true" />
              模拟操盘今日动作
            </span>
            {unreadCount > 0 ? (
              <Pill tone="up">{unreadCount} 笔新动作</Pill>
            ) : (
              <Pill tone="gold">今日 {todayTrades.length} 笔</Pill>
            )}
          </div>
          <p className="mt-1 text-xs text-[var(--color-ink-faint)]">
            按规则自动成交的纪律参考 · 非实盘
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {unreadCount > 0 && (
            <button
              type="button"
              disabled={acking}
              onClick={() => void ack()}
              className="inline-flex min-h-8 items-center gap-1 rounded-lg bg-[var(--color-accent)] px-2.5 py-1 text-xs font-medium text-white transition-colors hover:bg-[var(--color-accent-strong)] disabled:opacity-60"
            >
              <Check size={13} weight="bold" aria-hidden="true" />
              {acking ? "确认中" : "知道了"}
            </button>
          )}
          <Link
            to="/paper"
            className="inline-flex min-h-8 items-center gap-1 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-2.5 py-1 text-xs font-medium text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-accent)]/45 hover:text-[var(--color-ink)]"
          >
            查看模拟账户
            <ArrowRight size={13} aria-hidden="true" />
          </Link>
        </div>
      </div>

      <ul className="mt-3 divide-y divide-[var(--color-line-soft)] border-t border-[var(--color-line-soft)]">
        {items.map((trade) => {
          const isUnread = trade.id > lastSeenTradeId;
          const meta = paperActionMeta(trade.action, trade.reason_code);
          const isExit = trade.action === "sell" || trade.action === "reduce";
          return (
            <li
              key={trade.id}
              className="flex flex-wrap items-center gap-x-3 gap-y-1.5 py-2.5 text-xs"
            >
              <div className="flex items-center gap-2">
                {isUnread && (
                  <span
                    aria-label="未读动作"
                    className="h-2 w-2 shrink-0 rounded-full bg-[var(--color-up)]"
                  />
                )}
                <span className="tnum text-[var(--color-ink-faint)]">
                  {formatPaperTime(trade.ts, date)}
                </span>
                <span
                  className={`inline-flex rounded-md border px-2 py-0.5 font-semibold ${meta.badgeClass}`}
                >
                  {meta.label}
                </span>
              </div>
              <StockLink
                code={trade.code}
                name={trade.name}
                className="inline-flex items-baseline gap-1.5 font-medium text-[var(--color-ink)] transition-colors hover:text-[var(--color-accent-strong)]"
              >
                <span>{trade.name}</span>
                <span className="tnum text-[var(--color-ink-faint)]">{trade.code}</span>
              </StockLink>
              <span className="tnum text-[var(--color-ink-soft)]">
                成交 {fmtNum(trade.fill_price, 3)} × {trade.shares} 股
              </span>
              {isExit && (
                <span className={`tnum font-medium ${dirColor(trade.realized_pnl)}`}>
                  已实现 {trade.realized_pnl >= 0 ? "+" : ""}
                  {fmtNum(trade.realized_pnl, 2)}
                </span>
              )}
              <span className="min-w-0 flex-1 basis-full text-[var(--color-ink-soft)] sm:basis-auto">
                {trade.reason}
              </span>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
