import type { ReactNode } from "react";
import { fmtNum, fmtPct, dirColor } from "../lib/format";
import StockLink from "./StockLink";

export interface QuoteRow {
  code: string;
  name: string;
  price: number;
  last_close: number;
  change_pct: number;
}

export default function StockQuoteTable({
  rows,
  trading,
  renderAction,
  emptyLabel = "暂无数据",
}: {
  rows: QuoteRow[];
  trading: boolean;
  renderAction?: (row: QuoteRow) => ReactNode;
  emptyLabel?: string;
}) {
  if (rows.length === 0) {
    return (
      <div className="grid min-h-32 place-items-center px-5 py-8 text-center text-sm text-[var(--color-ink-faint)]">
        {emptyLabel}
      </div>
    );
  }
  return (
    <>
      <div className="hidden overflow-x-auto md:block">
        <table className="w-full text-sm">
          <thead>
            <tr className="bg-[var(--color-surface2)]/55 text-[11px] font-medium text-[var(--color-ink-faint)]">
              <th className="px-4 py-2.5 text-left font-normal">名称</th>
              <th className="px-4 py-2.5 text-right font-normal">
                {trading ? "现价" : "收盘价"}
              </th>
              <th className="px-4 py-2.5 text-right font-normal">
                {trading ? "涨跌幅" : "今日涨跌幅"}
              </th>
              {renderAction && <th className="px-4 py-2.5 text-right font-normal">操作</th>}
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--color-line-soft)]">
            {rows.map((r) => (
              <tr key={r.code} className="hover:bg-[var(--color-surface2)]/40">
                <td className="px-4 py-3">
                  <StockLink code={r.code} name={r.name} className="block">
                    <div className="font-medium text-[var(--color-ink)]">{r.name}</div>
                    <div className="tnum text-xs text-[var(--color-ink-faint)]">{r.code}</div>
                  </StockLink>
                </td>
                <td className={`tnum px-4 py-3 text-right font-semibold ${dirColor(r.change_pct)}`}>
                  {fmtNum(r.price)}
                </td>
                <td className={`tnum px-4 py-3 text-right ${dirColor(r.change_pct)}`}>
                  {fmtPct(r.change_pct)}
                </td>
                {renderAction && <td className="px-4 py-3 text-right">{renderAction(r)}</td>}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="space-y-2 p-2 md:hidden">
        {rows.map((r) => (
          <div
            key={r.code}
            className="rounded-lg border border-[var(--color-line-soft)] bg-[var(--color-surface)] p-3"
          >
            <div className="flex items-start justify-between gap-2">
              <StockLink code={r.code} name={r.name} className="min-w-0 flex-1">
                <div className="truncate font-medium text-[var(--color-ink)]">{r.name}</div>
                <div className="tnum text-xs text-[var(--color-ink-faint)]">{r.code}</div>
              </StockLink>
              {renderAction && <div className="shrink-0">{renderAction(r)}</div>}
            </div>
            <div className={`tnum mt-2 flex items-baseline gap-2 ${dirColor(r.change_pct)}`}>
              <span className="text-lg font-semibold">{fmtNum(r.price)}</span>
              <span className="text-sm">{fmtPct(r.change_pct)}</span>
            </div>
          </div>
        ))}
      </div>
    </>
  );
}
