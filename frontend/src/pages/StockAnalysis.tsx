import { useState } from "react";
import { useParams, useNavigate } from "react-router-dom";
import { X } from "@phosphor-icons/react";
import StockSearch from "../components/StockSearch";
import BoardSearchPanel from "../components/BoardSearchPanel";
import {
  getStockHistory,
  addStockHistory,
  clearStockHistory,
  type StockHist,
} from "../lib/history";
import StockDetail from "./stock/StockDetail";

export default function StockAnalysis() {
  const { code } = useParams();
  const navigate = useNavigate();
  const [hist, setHist] = useState<StockHist[]>(getStockHistory());
  const [mode, setMode] = useState<"code" | "board">("code");

  function recordHistory(item: StockHist) {
    addStockHistory(item);
    setHist(getStockHistory());
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-semibold text-[var(--color-ink)]">综合分析</h1>
        <div className="flex w-fit gap-1 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] p-1" aria-label="搜索方式">
        <button
          type="button"
          onClick={() => setMode("code")}
          aria-pressed={mode === "code"}
          className={`min-h-11 rounded-md px-4 text-sm font-medium transition-colors ${
            mode === "code"
              ? "bg-[var(--color-accent)] text-white"
              : "text-[var(--color-ink-soft)] hover:text-[var(--color-ink)]"
          }`}
        >
          按代码搜
        </button>
        <button
          type="button"
          onClick={() => setMode("board")}
          aria-pressed={mode === "board"}
          className={`min-h-11 rounded-md px-4 text-sm font-medium transition-colors ${
            mode === "board"
              ? "bg-[var(--color-accent)] text-white"
              : "text-[var(--color-ink-soft)] hover:text-[var(--color-ink)]"
          }`}
        >
          按板块搜
        </button>
        </div>
      </div>

      {mode === "board" ? (
        <BoardSearchPanel />
      ) : (
        <>
          <StockSearch initial={code || ""} onPick={(c) => navigate(`/stock/${c}`)} />

          <RecentBar
            hist={hist}
            activeCode={code}
            onPick={(c) => navigate(`/stock/${c}`)}
            onClear={() => {
              clearStockHistory();
              setHist([]);
            }}
          />

          {!code ? (
            <Empty />
          ) : (
            <StockDetail code={code} onNameResolved={recordHistory} />
          )}
        </>
      )}
    </div>
  );
}

function RecentBar({
  hist,
  activeCode,
  onPick,
  onClear,
}: {
  hist: StockHist[];
  activeCode?: string;
  onPick: (code: string) => void;
  onClear: () => void;
}) {
  if (hist.length === 0) return null;
  return (
    <div className="flex flex-wrap items-center gap-2">
      <span className="text-xs text-[var(--color-ink-faint)]">最近查看</span>
      {hist.map((h) => {
        const on = h.code === activeCode;
        return (
          <button
            key={h.code}
            onClick={() => onPick(h.code)}
            className={`flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs transition-colors ${
              on
                ? "border-[var(--color-accent)]/50 bg-[var(--color-accent-soft)] text-[var(--color-accent-strong)]"
                : "border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-soft)] hover:border-[var(--color-accent)] hover:text-[var(--color-ink)]"
            }`}
          >
            <span>{h.name}</span>
            <span className="tnum text-[var(--color-ink-faint)]">{h.code}</span>
          </button>
        );
      })}
      <button
        onClick={onClear}
        title="清空历史"
        className="ml-1 flex items-center gap-1 text-xs text-[var(--color-ink-faint)] transition-colors hover:text-[var(--color-ink-soft)]"
      >
        <X size={12} /> 清空
      </button>
    </div>
  );
}

function Empty() {
  return (
    <div className="grid place-items-center rounded-lg border border-dashed border-[var(--color-line)] py-24 text-center">
      <div>
        <p className="text-base text-[var(--color-ink-soft)]">
          输入 A 股 / ETF 代码开始综合分析
        </p>
        <p className="mt-1.5 text-sm text-[var(--color-ink-faint)]">
          个股覆盖行情、资金流、板块、财务、估值、研报与公告；ETF 额外提供 IOPV、溢折价与季报重仓
        </p>
        <div className="mt-4 flex flex-wrap justify-center gap-2">
          {["600519", "000858", "688017", "300750", "513310"].map((c) => (
            <a
              key={c}
              href={`/stock/${c}`}
              className="tnum rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] px-3 py-1.5 text-sm text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-accent)] hover:text-[var(--color-accent-strong)]"
            >
              {c}
            </a>
          ))}
        </div>
      </div>
    </div>
  );
}
