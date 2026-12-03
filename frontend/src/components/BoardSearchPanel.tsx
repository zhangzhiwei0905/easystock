import { useState, useCallback } from "react";
import { MagnifyingGlass } from "@phosphor-icons/react";
import { api } from "../api/client";
import { Loading, ErrorBox, EmptyState } from "./ui";
import StockQuoteTable, { type QuoteRow } from "./StockQuoteTable";
import AddToGroupButton from "./AddToGroupButton";
import { isTradingHours } from "../lib/trading";

interface BoardHit {
  code: string;
  name: string;
  change_pct: number;
}

export default function BoardSearchPanel() {
  const [q, setQ] = useState("");
  const [boards, setBoards] = useState<BoardHit[]>([]);
  const [activeBoard, setActiveBoard] = useState("");
  const [rows, setRows] = useState<QuoteRow[]>([]);
  const [matchedBy, setMatchedBy] = useState("");
  const [searched, setSearched] = useState(false);
  const [searching, setSearching] = useState(false);
  const [loadingStocks, setLoadingStocks] = useState(false);
  const [err, setErr] = useState("");
  const trading = isTradingHours();

  const loadStocks = useCallback(async (boardCode: string) => {
    setLoadingStocks(true);
    setErr("");
    try {
      const r = await api.get<{ rows: QuoteRow[] }>(`/api/discover/board/${boardCode}/stocks`);
      setRows(r.rows);
    } catch {
      setErr("加载成分股失败");
    } finally {
      setLoadingStocks(false);
    }
  }, []);

  async function search() {
    const query = q.trim();
    if (!query) return;
    setSearching(true);
    setSearched(true);
    setErr("");
    setBoards([]);
    setRows([]);
    setMatchedBy("");
    try {
      const r = await api.get<{ boards: BoardHit[]; matched_by: string }>(
        `/api/discover/boards?q=${encodeURIComponent(query)}`
      );
      setBoards(r.boards);
      setMatchedBy(r.matched_by);
      if (r.boards.length === 0) {
        setErr("未找到相关板块，换个词试试");
      } else {
        setActiveBoard(r.boards[0].code);
        loadStocks(r.boards[0].code);
      }
    } catch {
      setErr("搜索失败");
    } finally {
      setSearching(false);
    }
  }

  function pickBoard(code: string) {
    setActiveBoard(code);
    loadStocks(code);
  }

  return (
    <div className="space-y-4">
      <div className="flex gap-2">
        <div className="relative flex-1">
          <MagnifyingGlass
            size={18}
            className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-[var(--color-ink-faint)]"
          />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && search()}
            placeholder="按板块/主题搜索，如 光通信、机器人、光伏"
            className="w-full rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] py-3 pl-11 pr-4 text-sm text-[var(--color-ink)] outline-none transition-colors placeholder:text-[var(--color-ink-faint)] focus:border-[var(--color-accent)]"
          />
        </div>
        <button
          onClick={search}
          className="rounded-lg bg-[var(--color-accent)] px-5 text-sm font-medium text-white transition-transform active:scale-[0.98]"
        >
          搜索
        </button>
      </div>

      {searching && <Loading label="搜索板块中" />}
      {err && <ErrorBox message={err} />}

      {matchedBy === "ai_direct" && boards.length > 0 && (
        <p className="text-xs text-[var(--color-ink-faint)]">
          没有找到对应的官方板块，以下是 DeepSeek 结合真实行情推荐的相关个股，仅供参考
        </p>
      )}

      {boards.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {boards.map((b) => {
            const isAiBoard = b.code.startsWith("ai:");
            return (
              <button
                key={b.code}
                onClick={() => pickBoard(b.code)}
                className={`rounded-full border px-3 py-1.5 text-xs font-medium transition-colors ${
                  b.code === activeBoard
                    ? "border-[var(--color-accent)]/50 bg-[var(--color-accent-soft)] text-[var(--color-accent-strong)]"
                    : "border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-soft)] hover:border-[var(--color-accent)]/50"
                }`}
              >
                {b.name}
                {!isAiBoard && (
                  <span
                    className={`tnum ml-1.5 ${
                      b.change_pct >= 0 ? "text-[var(--color-up)]" : "text-[var(--color-down)]"
                    }`}
                  >
                    {b.change_pct > 0 ? "+" : ""}
                    {b.change_pct}%
                  </span>
                )}
              </button>
            );
          })}
        </div>
      )}

      {loadingStocks ? (
        <Loading label="加载成分股行情" />
      ) : (
        boards.length > 0 && (
          <StockQuoteTable
            rows={rows}
            trading={trading}
            emptyLabel="该板块暂无成分股数据"
            renderAction={(row) => <AddToGroupButton code={row.code} name={row.name} />}
          />
        )
      )}

      {!searched && (
        <EmptyState label="输入板块或主题词，找到相关个股实时行情" />
      )}
    </div>
  );
}
