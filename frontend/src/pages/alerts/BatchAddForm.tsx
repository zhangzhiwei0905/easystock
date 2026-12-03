import { useEffect, useState } from "react";
import { Plus, X } from "@phosphor-icons/react";
import { api, ApiError } from "../../api/client";
import { useFetch } from "../../lib/useFetch";
import { Card, CardHead, ErrorBox } from "../../components/ui";

interface WatchlistResp {
  rows: { code: string; name: string; price: number; change_pct: number }[];
}

interface SuggestResp {
  ok: boolean;
  reason?: string;
  s1?: number;
  s2?: number;
  ma5?: number;
}

type LineKey = "s1" | "s2" | "ma5";

const LINE_META: { key: LineKey; label: string }[] = [
  { key: "s1", label: "买点线" },
  { key: "s2", label: "最后一道线" },
  { key: "ma5", label: "减仓线" },
];

/**
 * 批量加规则：自选股多选 × 买点/卖点模板一次挂多只。
 * 每股提交前拉 suggest（失败跳过该股并汇报），线位每日 08:55 自动重算。
 */
export default function BatchAddForm({ onCreated }: { onCreated: () => void }) {
  const [open, setOpen] = useState(false);
  const watchState = useFetch<WatchlistResp>("/api/watchlist");
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [lines, setLines] = useState<Record<LineKey, boolean>>({
    s1: true,
    s2: true,
    ma5: true,
  });
  const [tolerancePct, setTolerancePct] = useState("");
  const [note, setNote] = useState("");
  const [running, setRunning] = useState(false);
  const [progress, setProgress] = useState({ done: 0, total: 0 });
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");

  const stocks = watchState.data?.rows ?? [];
  const chosenLines = LINE_META.filter((m) => lines[m.key]);

  // 打开才拉自选（useFetch 缓存 + 懒加载平衡：首次打开拉一次）
  useEffect(() => {
    if (open && !watchState.data) void watchState.reload();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  function togglePick(code: string) {
    setPicked((prev) => {
      const next = new Set(prev);
      if (next.has(code)) next.delete(code);
      else next.add(code);
      return next;
    });
  }

  function toggleAll() {
    setPicked((prev) =>
      prev.size === stocks.length
        ? new Set()
        : new Set(stocks.map((s) => s.code)),
    );
  }

  async function submit() {
    if (running) return;
    if (picked.size === 0) {
      setErr("请先勾选要盯的股票");
      return;
    }
    if (chosenLines.length === 0) {
      setErr("请至少勾选一个买点或卖点");
      return;
    }
    let tolerance: number | undefined;
    const tolInput = tolerancePct.trim();
    if (tolInput) {
      const pct = Number(tolInput);
      if (!Number.isFinite(pct) || pct <= 0 || pct > 5) {
        setErr("容差需在 (0, 5]% 区间，留空用默认 0.25%");
        return;
      }
      tolerance = pct / 100;
    }
    setRunning(true);
    setErr("");
    setMsg("");
    setProgress({ done: 0, total: picked.size });
    let created = 0;
    const failures: string[] = [];
    for (const code of picked) {
      const stock = stocks.find((s) => s.code === code);
      try {
        const suggest = await api.get<SuggestResp>(`/api/alerts/suggest?code=${code}`);
        if (!suggest.ok) {
          failures.push(`${stock?.name ?? code}：建议线位不可用（${suggest.reason ?? "无数据"}），已跳过`);
        } else {
          for (const meta of chosenLines) {
            const level = suggest[meta.key];
            if (level == null || level <= 0) continue;
            try {
              await api.post("/api/alerts/rules", {
                code,
                name: stock?.name || code,
                line: meta.key,
                price_level: level,
                auto_level: 1,
                ...(tolerance !== undefined ? { tolerance } : {}),
                ...(note.trim() ? { note: note.trim() } : {}),
              });
              created += 1;
            } catch (e) {
              failures.push(
                `${stock?.name ?? code} ${meta.label}：${e instanceof ApiError ? e.message : "添加失败"}`,
              );
            }
          }
        }
      } catch (e) {
        failures.push(`${stock?.name ?? code}：${e instanceof ApiError ? e.message : "建议线位拉取失败"}`);
      }
      setProgress((p) => ({ ...p, done: p.done + 1 }));
    }
    setRunning(false);
    if (created > 0) {
      setMsg(`已添加 ${created} 条规则${failures.length ? `；${failures.length} 项未成功` : ""}`);
      onCreated();
    }
    if (failures.length > 0) setErr(failures.slice(0, 5).join("；") + (failures.length > 5 ? "…" : ""));
  }

  return (
    <Card>
      <CardHead
        title="批量加规则（自选股）"
        desc="勾选自选股，统一套用买点、减仓线和最后一道线；没有可用价位的股票自动跳过"
        right={
          <button
            onClick={() => setOpen((v) => !v)}
            className="flex items-center gap-1 rounded-lg border border-[var(--color-line)] px-3 py-1.5 text-xs font-medium text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-accent)]/50 hover:text-[var(--color-ink)]"
          >
            {open ? <X size={13} weight="bold" /> : <Plus size={13} weight="bold" />}
            {open ? "收起" : "批量添加"}
          </button>
        }
      />
      {open && (
        <div className="space-y-3 border-t border-[var(--color-line-soft)] px-5 py-4">
          {watchState.loading ? (
            <div className="text-xs text-[var(--color-ink-faint)]">加载自选股…</div>
          ) : stocks.length === 0 ? (
            <div className="text-xs text-[var(--color-ink-faint)]">
              分组为空：请先在「自选分组」里添加股票
            </div>
          ) : (
            <>
              <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
                <label className="flex cursor-pointer items-center gap-1.5 font-medium text-[var(--color-ink)]">
                  <input
                    type="checkbox"
                    checked={picked.size === stocks.length && stocks.length > 0}
                    onChange={toggleAll}
                    className="h-4 w-4 accent-[var(--color-accent)]"
                  />
                  全选（{stocks.length} 只）
                </label>
                {LINE_META.map((meta) => (
                  <label key={meta.key} className="flex cursor-pointer items-center gap-1.5">
                    <input
                      type="checkbox"
                      checked={lines[meta.key]}
                      onChange={() =>
                        setLines((prev) => ({ ...prev, [meta.key]: !prev[meta.key] }))
                      }
                      className="h-4 w-4 accent-[var(--color-accent)]"
                    />
                    <span className="text-[var(--color-ink)]">{meta.label}</span>
                  </label>
                ))}
                <input
                  value={tolerancePct}
                  onChange={(e) => setTolerancePct(e.target.value)}
                  inputMode="decimal"
                  placeholder="容差% · 默认 0.25"
                  className="w-32 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] px-2.5 py-1 text-xs text-[var(--color-ink)] outline-none focus:border-[var(--color-accent)]"
                />
                <input
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  placeholder="备注（可选，对全部生效）"
                  className="min-w-40 flex-1 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] px-2.5 py-1 text-xs text-[var(--color-ink)] outline-none focus:border-[var(--color-accent)]"
                />
              </div>
              <div className="grid max-h-56 grid-cols-2 gap-x-4 gap-y-1 overflow-y-auto sm:grid-cols-3 lg:grid-cols-4">
                {stocks.map((s) => (
                  <label key={s.code} className="flex cursor-pointer items-center gap-2 text-sm">
                    <input
                      type="checkbox"
                      checked={picked.has(s.code)}
                      onChange={() => togglePick(s.code)}
                      className="h-4 w-4 accent-[var(--color-accent)]"
                    />
                    <span className="truncate text-[var(--color-ink)]">{s.name}</span>
                    <span className="tnum text-xs text-[var(--color-ink-faint)]">
                      {s.change_pct > 0 ? "+" : ""}
                      {s.change_pct?.toFixed?.(1) ?? s.change_pct}%
                    </span>
                  </label>
                ))}
              </div>
              <div className="flex items-center gap-3">
                <button
                  onClick={submit}
                  disabled={running || picked.size === 0}
                  className="rounded-lg bg-[var(--color-accent)] px-4 py-1.5 text-sm font-medium text-white transition-transform active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {running
                    ? `处理中 ${progress.done}/${progress.total}…`
                    : `为 ${picked.size} 只股票添加 ${chosenLines.length} 条线`}
                </button>
                {running && (
                  <span className="tnum text-xs text-[var(--color-ink-faint)]">
                    {progress.done}/{progress.total}
                  </span>
                )}
                {msg && <span className="text-xs text-[var(--color-up)]">{msg}</span>}
              </div>
              {err && <ErrorBox message={err} />}
            </>
          )}
        </div>
      )}
    </Card>
  );
}
