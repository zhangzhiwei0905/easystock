import { useState } from "react";
import { Sparkle, ArrowsClockwise } from "@phosphor-icons/react";
import { useFetch } from "../lib/useFetch";
import { api, ApiError } from "../api/client";
import { Card, Loading, ErrorBox } from "../components/ui";
import Markdown from "../components/Markdown";
import StockLink from "../components/StockLink";
import { fmtNum, fmtPct, dirColor } from "../lib/format";
import { isTradingHours } from "../lib/trading";

interface WatchRow {
  code: string;
  name: string;
  price: number;
  last_close: number;
  change_pct: number;
  analysis: string | null;
  generated_at: string | null;
}

export default function Watchlist() {
  const { data, loading, reload } = useFetch<{ rows: WatchRow[] }>("/api/watchlist");
  const [batchBusy, setBatchBusy] = useState(false);
  const [batchMsg, setBatchMsg] = useState("");
  const trading = isTradingHours();

  async function analyzeAll() {
    setBatchBusy(true);
    setBatchMsg("");
    try {
      const r = await api.post<{ success: string[]; failed: { code: string; error: string }[] }>(
        "/api/watchlist/analyze-all"
      );
      setBatchMsg(`成功 ${r.success.length} / 失败 ${r.failed.length}`);
      reload();
    } catch (e) {
      setBatchMsg(e instanceof ApiError ? e.message : "批量生成失败");
    } finally {
      setBatchBusy(false);
    }
  }

  if (loading) return <Loading label="加载明日关注" />;

  const rows = data?.rows || [];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-[var(--color-ink)]">明日关注</h1>
          <p className="mt-1 text-xs text-[var(--color-ink-faint)]">
            在综合分析页/板块知识页点"加入分组"选中"明日关注"来添加股票
          </p>
        </div>
        <div className="flex items-center gap-2">
          {batchMsg && <span className="text-xs text-[var(--color-ink-faint)]">{batchMsg}</span>}
          <button
            onClick={analyzeAll}
            disabled={batchBusy || rows.length === 0}
            className="flex min-h-11 items-center gap-1.5 rounded-lg bg-[var(--color-accent)] px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-[color-mix(in_srgb,var(--color-accent)_88%,black)] disabled:opacity-50"
          >
            <Sparkle size={15} weight="bold" />
            {batchBusy ? "生成中…" : "一键分析全部"}
          </button>
        </div>
      </div>

      {rows.length === 0 && (
        <Card>
          <div className="px-5 py-10 text-center text-sm text-[var(--color-ink-faint)]">
            明日关注还没有股票，去综合分析页或板块知识页点"加入分组"添加
          </div>
        </Card>
      )}

      <div className="space-y-4">
        {rows.map((r) => (
          <WatchCard key={r.code} row={r} trading={trading} onChanged={reload} />
        ))}
      </div>
    </div>
  );
}

function WatchCard({
  row,
  trading,
  onChanged,
}: {
  row: WatchRow;
  trading: boolean;
  onChanged: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  async function generate() {
    setBusy(true);
    setErr("");
    try {
      const r = await api.post<{ ok: boolean; error?: string }>(
        `/api/watchlist/${row.code}/analyze`
      );
      if (!r.ok) setErr(r.error || "生成失败");
      onChanged();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "生成失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <div className="flex items-center justify-between gap-3 px-5 py-4">
        <StockLink code={row.code} name={row.name} className="min-w-0">
          <div className="font-medium text-[var(--color-ink)]">
            {row.name}
            <span className="tnum ml-2 text-xs font-normal text-[var(--color-ink-faint)]">
              {row.code}
            </span>
          </div>
        </StockLink>
        <div className={`tnum flex items-baseline gap-2 ${dirColor(row.change_pct)}`}>
          <span className="text-lg font-semibold">{fmtNum(row.price)}</span>
          <span className="text-sm">{fmtPct(row.change_pct)}</span>
          <span className="text-xs text-[var(--color-ink-faint)]">
            {trading ? "实时" : "收盘"}
          </span>
        </div>
      </div>
      <div className="border-t border-[var(--color-line-soft)] px-5 py-4">
        {err && (
          <div className="mb-3">
            <ErrorBox message={err} />
          </div>
        )}
        {row.analysis ? (
          <>
            <Markdown>{row.analysis}</Markdown>
            <div className="mt-3 flex items-center justify-between border-t border-[var(--color-line-soft)] pt-3">
              <span className="text-xs text-[var(--color-ink-faint)]">
                生成于 {row.generated_at}
              </span>
              <button
                onClick={generate}
                disabled={busy}
                className="flex items-center gap-1.5 rounded-lg border border-[var(--color-line)] px-3 py-1.5 text-xs text-[var(--color-ink-soft)] hover:border-[var(--color-accent)] hover:text-[var(--color-accent-strong)] disabled:opacity-50"
              >
                <ArrowsClockwise size={13} />
                {busy ? "生成中…" : "重新生成"}
              </button>
            </div>
          </>
        ) : (
          <button
            onClick={generate}
            disabled={busy}
            className="flex items-center gap-1.5 rounded-lg bg-[var(--color-accent)] px-4 py-2 text-sm font-medium text-white transition-transform active:scale-[0.98] disabled:opacity-50"
          >
            <Sparkle size={15} weight="bold" />
            {busy ? "生成中…" : "生成分析"}
          </button>
        )}
      </div>
    </Card>
  );
}
