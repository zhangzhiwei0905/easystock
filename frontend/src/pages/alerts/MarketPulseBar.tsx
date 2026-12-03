import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { dirColor, fmtNum, fmtPct, fmtSignedNum } from "../../lib/format";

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

export default function MarketPulseBar({
  trading,
  endpoint = "/api/portfolio/market-pulse",
  variant = "compact",
}: {
  trading: boolean;
  endpoint?: string;
  variant?: "compact" | "prominent";
}) {
  const [indices, setIndices] = useState<MarketIndex[]>([]);

  useEffect(() => {
    let stopped = false;
    const load = async () => {
      try {
        const res = await api.get<MarketPulseResp>(endpoint);
        if (!stopped && Array.isArray(res?.indices)) {
          setIndices(res.indices);
        }
      } catch {
        /* 大盘温度条属辅助信息，静默降级不打断主盯盘 */
      }
    };
    void load();
    const timer = window.setInterval(() => {
      if (trading && document.visibilityState === "visible") {
        void load();
      }
    }, 15000);
    const onVisible = () => {
      if (document.visibilityState === "visible" && trading) {
        void load();
      }
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      stopped = true;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [trading, endpoint]);

  if (indices.length === 0) return null;

  if (variant === "prominent") {
    return (
      <section aria-label="大盘行情" className="space-y-2">
        <div className="flex items-center justify-between px-0.5">
          <span className="text-xs font-semibold tracking-wide text-[var(--color-ink-soft)]">
            大盘行情
          </span>
          <span className="inline-flex items-center gap-1.5 text-[11px] text-[var(--color-ink-faint)]">
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                trading ? "animate-pulse bg-[var(--color-up)]" : "bg-[var(--color-ink-faint)]"
              }`}
            />
            {trading ? "盘中实时指数" : "收盘指数"}
          </span>
        </div>
        <div className="grid grid-cols-2 gap-2.5 lg:grid-cols-4">
          {indices.map((idx) => {
            const pct = idx.change_pct ?? 0;
            const cardTone =
              pct > 0
                ? "border-[var(--color-up)]/25 bg-[var(--color-up-soft)]/50"
                : pct < 0
                  ? "border-[var(--color-down)]/25 bg-[var(--color-down-soft)]/50"
                  : "border-[var(--color-line)] bg-[var(--color-surface)]";
            const badgeTone =
              pct > 0
                ? "bg-[var(--color-up)]/15 text-[var(--color-up)]"
                : pct < 0
                  ? "bg-[var(--color-down)]/15 text-[var(--color-down)]"
                  : "bg-[var(--color-surface2)] text-[var(--color-flat)]";
            return (
              <div
                key={idx.code}
                className={`rounded-lg border px-4 py-3 transition-colors ${cardTone}`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-[var(--color-ink)]">{idx.name}</span>
                  <span className={`tnum rounded-full px-2 py-0.5 text-xs font-bold ${badgeTone}`}>
                    {fmtPct(idx.change_pct)}
                  </span>
                </div>
                <div className="mt-2 flex items-baseline justify-between gap-2">
                  <span className={`tnum text-xl font-bold tracking-tight sm:text-2xl ${dirColor(idx.change_pct)}`}>
                    {fmtNum(idx.price)}
                  </span>
                  {idx.change_amt !== undefined && idx.change_amt !== null && (
                    <span className={`tnum text-xs font-medium ${dirColor(idx.change_pct)}`}>
                      {fmtSignedNum(idx.change_amt)}
                    </span>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </section>
    );
  }

  return (
    <div
      aria-label="大盘环境参考"
      className="grid grid-cols-2 gap-x-3 gap-y-2 rounded-lg border border-[var(--color-line-soft)] bg-[var(--color-surface)]/60 px-3 py-2 text-[11px] sm:flex sm:flex-wrap sm:items-center sm:gap-x-4 sm:gap-y-1.5"
    >
      <span className="col-span-2 text-[var(--color-ink-faint)] sm:col-span-1">大盘</span>
      {indices.map((idx) => (
        <div key={idx.code} className="flex items-baseline justify-between gap-1.5 sm:justify-start">
          <span className="text-[var(--color-ink-soft)]">{idx.name}</span>
          <span className="flex items-baseline gap-1.5">
            <span className="tnum text-[var(--color-ink)]">{fmtNum(idx.price)}</span>
            <span className={`tnum font-medium ${dirColor(idx.change_pct)}`}>
              {fmtPct(idx.change_pct)}
            </span>
          </span>
        </div>
      ))}
    </div>
  );
}
