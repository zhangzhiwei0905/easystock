import { ArrowRight, BellRinging, Check } from "@phosphor-icons/react";
import { Link, useLocation } from "react-router-dom";
import { dirColor, fmtNum } from "../lib/format";
import {
  formatPaperTime,
  paperActionMeta,
  usePaperNotifications,
} from "../lib/paperNotifications";
import StockLink from "./StockLink";
import { Pill } from "./ui";

const MAX_BANNER_ROWS = 3;

/** 跨页面顶部模拟操盘提醒条：盯盘页与模拟操盘页各有专属展示，此处自动退让。 */
export function PaperActionBanner() {
  const { pathname } = useLocation();
  const { unreadCount, unreadTrades, date, acking, ack } = usePaperNotifications();

  if (unreadCount <= 0 || unreadTrades.length === 0) return null;
  if (pathname.startsWith("/paper") || pathname.startsWith("/alerts")) return null;

  const preview = unreadTrades.slice(0, MAX_BANNER_ROWS);
  const restCount = unreadCount - preview.length;

  return (
    <section
      aria-label="模拟操盘新动作提醒"
      className="mb-5 rounded-lg border border-[var(--color-gold)]/45 bg-[var(--color-surface)] p-4 shadow-[var(--shadow-card)]"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 text-sm font-semibold text-[var(--color-ink)]">
            <BellRinging size={17} weight="fill" className="text-[var(--color-gold)]" aria-hidden="true" />
            模拟操盘有新动作
          </span>
          <Pill tone="gold">交易指导参考</Pill>
          <Pill tone="up">{unreadCount} 笔未读</Pill>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Link
            to="/paper"
            className="inline-flex min-h-8 items-center gap-1 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-2.5 py-1 text-xs font-medium text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-accent)]/45 hover:text-[var(--color-ink)]"
          >
            去模拟操盘
            <ArrowRight size={13} aria-hidden="true" />
          </Link>
          <button
            type="button"
            disabled={acking}
            onClick={() => void ack()}
            className="inline-flex min-h-8 items-center gap-1 rounded-lg bg-[var(--color-accent)] px-3 py-1 text-xs font-medium text-white transition-colors hover:bg-[var(--color-accent-strong)] disabled:opacity-60"
          >
            <Check size={13} weight="bold" aria-hidden="true" />
            {acking ? "确认中" : "知道了"}
          </button>
        </div>
      </div>

      <ul className="mt-3 divide-y divide-[var(--color-line-soft)] border-t border-[var(--color-line-soft)]">
        {preview.map((trade) => {
          const meta = paperActionMeta(trade.action, trade.reason_code);
          const isExit = trade.action === "sell" || trade.action === "reduce";
          return (
            <li
              key={trade.id}
              className="flex flex-wrap items-center gap-x-3 gap-y-1.5 py-2.5 text-xs"
            >
              <span className="tnum shrink-0 text-[var(--color-ink-faint)]">
                {formatPaperTime(trade.ts, date)}
              </span>
              <span
                className={`inline-flex shrink-0 rounded-md border px-2 py-0.5 font-semibold ${meta.badgeClass}`}
              >
                {meta.label}
              </span>
              <StockLink
                code={trade.code}
                name={trade.name}
                className="inline-flex items-baseline gap-1.5 font-medium text-[var(--color-ink)] transition-colors hover:text-[var(--color-accent-strong)]"
              >
                <span>{trade.name}</span>
                <span className="tnum text-[var(--color-ink-faint)]">{trade.code}</span>
              </StockLink>
              <span className="tnum text-[var(--color-ink-soft)]">
                @ {fmtNum(trade.fill_price, 3)} · {trade.shares} 股
              </span>
              {isExit && (
                <span className={`tnum font-medium ${dirColor(trade.realized_pnl)}`}>
                  {trade.realized_pnl >= 0 ? "+" : ""}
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

      {restCount > 0 && (
        <p className="mt-2 text-xs text-[var(--color-ink-faint)]">
          另有 {restCount} 笔未读动作，可在模拟操盘页查看完整流水。
        </p>
      )}
    </section>
  );
}
