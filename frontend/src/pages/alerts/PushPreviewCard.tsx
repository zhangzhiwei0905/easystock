import { useEffect, useMemo, useRef, useState } from "react";
import { BellRinging, DeviceMobileCamera, DownloadSimple, Trash } from "@phosphor-icons/react";
import { api, ApiError } from "../../api/client";
import { Card, CardHead, ErrorBox } from "../../components/ui";
import StockSearch, { type Hit } from "../../components/StockSearch";
import type { AlertRule } from "../Alerts";

/** POST /api/alerts/preview 响应（与引擎推送同构） */
interface PreviewResp {
  code: string;
  name: string;
  merged: number;
  title: string;
  body: string;
  sound: string | null;
  group: string;
  url: string;
  live: { price: number; change_pct: number | null; vol_ratio: number | null } | null;
}

interface PreviewRow {
  line: string;
  direction: string;
  price: string; // 线位（自设行就是价位本身）
  note: string;
  firedPrice: string; // 可选"若在此价触发"；空 = 用实时行情
}

const LINE_OPTIONS = [
  { value: "s2", label: "最后一道线" },
  { value: "s1", label: "买点线" },
  { value: "ma5", label: "减仓线" },
  { value: "buy_zone", label: "买入区间沿" },
  { value: "pct", label: "涨跌幅%" },
  { value: "custom", label: "自设提醒价" },
];

const DIRECTION_OPTIONS = [
  { value: "break_below", label: "跌破" },
  { value: "touch", label: "触及" },
  { value: "cross_above", label: "涨破" },
];

const INPUT_CLS =
  "rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] px-2.5 py-1.5 text-sm text-[var(--color-ink)] outline-none transition-colors placeholder:text-[var(--color-ink-faint)] focus:border-[var(--color-accent)]";

function rowFromDirection(line: string): string {
  if (line === "s1" || line === "buy_zone") return "touch";
  return "break_below";
}

/** iOS 锁屏通知卡片 mockup：深色横幅 = 手机上实际看到的样子 */
function IosNotification({ title, body }: { title: string; body: string }) {
  return (
    <div className="w-full max-w-sm rounded-lg bg-neutral-900/95 p-3.5 shadow-lg ring-1 ring-white/10">
      <div className="flex gap-3">
        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-neutral-700">
          <BellRinging size={18} className="text-white" weight="fill" />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-baseline justify-between gap-2">
            <span className="text-xs font-medium text-white/60">盯盘</span>
            <span className="text-xs text-white/60">现在</span>
          </div>
          <div className="mt-0.5 truncate text-sm font-semibold text-white">{title}</div>
          <div className="mt-1 space-y-0.5">
            {body.split("\n").map((line, i) => (
              <p key={i} className="text-xs leading-relaxed text-white/75">
                {line}
              </p>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

/**
 * 推送预览（V2）：选股 + 任意线 → 后端生产渲染函数 + 当前配置 + 实时行情
 * 生成推送，前端按 iOS 通知卡片呈现；可真发一条到手机对照。
 * refreshKey 变化（设置保存后）自动重拉。
 * 规则数据由父组件传入（父页已拉 /api/alerts/rules；此处若再 useFetch 同一
 * path，401/空数据时"整页 Loading 卸载→重挂→重发"会形成请求风暴）。
 */
export default function PushPreviewCard({
  refreshKey,
  rules,
}: {
  refreshKey: number;
  rules: AlertRule[];
}) {
  const [stock, setStock] = useState<{ code: string; name: string }>({ code: "", name: "" });
  const [rows, setRows] = useState<PreviewRow[]>([
    { line: "s2", direction: "break_below", price: "", note: "", firedPrice: "" },
  ]);
  const [useLive, setUseLive] = useState(true);
  const [preview, setPreview] = useState<PreviewResp | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState("");
  const [sendMsg, setSendMsg] = useState("");
  const [sending, setSending] = useState(false);

  const validRows = rows.filter((r) => Number(r.price) > 0);
  const ready = /^\d{6}$/.test(stock.code) && validRows.length > 0;

  const body = useMemo(
    () =>
      JSON.stringify({
        code: stock.code,
        name: stock.name || undefined,
        use_live: useLive,
        items: validRows.map((r) => ({
          line: r.line,
          direction: r.direction,
          price_level: Number(r.price),
          note: r.note || undefined,
          fired_price: r.firedPrice ? Number(r.firedPrice) : undefined,
        })),
      }),
    [stock.code, stock.name, useLive, validRows],
  );

  // 参数/配置变化 500ms 防抖重拉（配置保存后 refreshKey 递增触发同一条链路）。
  // 序号守卫：防抖窗口外的陈旧响应不覆盖最新预览。
  const seqRef = useRef(0);
  useEffect(() => {
    if (!ready) {
      setPreview(null);
      setLoading(false);
      return;
    }
    const timer = window.setTimeout(() => {
      const seq = ++seqRef.current;
      setLoading(true);
      api
        .post<PreviewResp>("/api/alerts/preview", JSON.parse(body))
        .then((d) => {
          if (seq === seqRef.current) {
            setPreview(d);
            setErr("");
          }
        })
        .catch((e) => {
          if (seq === seqRef.current) setErr(e instanceof ApiError ? e.message : "预览拉取失败");
        })
        .finally(() => {
          if (seq === seqRef.current) setLoading(false);
        });
    }, 500);
    return () => window.clearTimeout(timer);
  }, [ready, body, refreshKey]);

  const rulesTimer = useRef<number | undefined>(undefined);
  function pick(code: string, hit?: Hit) {
    setStock({ code, name: hit?.name || "" });
    setSendMsg("");
    // 选股后 800ms 内等 rules 缓存就绪再尝试预填（无规则静默跳过）
    window.clearTimeout(rulesTimer.current);
    rulesTimer.current = window.setTimeout(() => loadTodayRules(code), 800);
  }

  function loadTodayCodes(code: string) {
    return rules.filter((r) => r.code === code);
  }

  function loadTodayRules(code: string) {
    const today = loadTodayCodes(code);
    if (today.length === 0) return;
    setRows(
      today.slice(0, 3).map((r) => ({
        line: r.line === "buy_zone" ? "buy_zone" : r.line,
        direction: r.direction,
        price: String(r.price_level),
        note: r.note || "",
        firedPrice: "",
      })),
    );
  }

  function setRow(idx: number, updates: Partial<PreviewRow>) {
    setRows((prev) => prev.map((r, i) => (i === idx ? { ...r, ...updates } : r)));
  }

  async function sendToPhone() {
    if (!preview || sending) return;
    setSending(true);
    try {
      const r = await api.post<{ ok: boolean; message: string }>("/api/alerts/test-push", {
        title: preview.title,
        body: preview.body,
        sound: preview.sound || undefined,
        group: preview.group,
        url: preview.url || undefined,
      });
      setSendMsg(r.message);
    } catch (e) {
      setSendMsg(e instanceof ApiError ? e.message : "发送失败");
    } finally {
      setSending(false);
    }
  }

  return (
    <Card>
      <CardHead
        title="推送预览"
        desc="选股并指定线位，按当前配置与实时行情渲染手机将收到的推送；改配置后自动重渲染"
        right={
          <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--color-ink-soft)]">
            <input
              type="checkbox"
              checked={useLive}
              onChange={(e) => setUseLive(e.target.checked)}
              className="h-4 w-4 accent-[var(--color-accent)]"
            />
            用实时行情
          </label>
        }
      />
      <div className="space-y-4 border-t border-[var(--color-line-soft)] px-5 py-4">
        <StockSearch
          onPick={pick}
          clearOnPick
          submitLabel="选定"
          placeholder="搜索要预览的股票：代码 / 名称或简写 / 拼音首字母"
        />
        {stock.code && (
          <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--color-ink-soft)]">
            已选
            <span className="font-medium text-[var(--color-ink)]">
              {stock.name || stock.code}
            </span>
            <span className="tnum">{stock.code}</span>
            {loadTodayCodes(stock.code).length > 0 && (
              <button
                onClick={() => loadTodayRules(stock.code)}
                className="flex items-center gap-1 rounded-lg border border-[var(--color-line)] px-2 py-1 text-xs transition-colors hover:border-[var(--color-accent)]/50 hover:text-[var(--color-ink)]"
              >
                <DownloadSimple size={12} />
                载入今日规则预填
              </button>
            )}
          </div>
        )}

        <div className="space-y-2">
          {rows.map((row, idx) => (
            <div key={idx} className="flex flex-wrap items-center gap-2">
              <select
                value={row.line}
                onChange={(e) =>
                  setRow(idx, {
                    line: e.target.value,
                    direction: rowFromDirection(e.target.value),
                  })
                }
                className={INPUT_CLS}
                aria-label="线型"
              >
                {LINE_OPTIONS.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
              <select
                value={row.direction}
                onChange={(e) => setRow(idx, { direction: e.target.value })}
                className={INPUT_CLS}
                aria-label="方向"
              >
                {DIRECTION_OPTIONS.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
              <input
                value={row.price}
                onChange={(e) => setRow(idx, { price: e.target.value })}
                inputMode="decimal"
                placeholder={row.line === "pct" ? "阈值% 如 3" : "线位，如 10.5"}
                className={`${INPUT_CLS} w-28`}
                aria-label="线位"
              />
              <input
                value={row.firedPrice}
                onChange={(e) => setRow(idx, { firedPrice: e.target.value })}
                inputMode="decimal"
                placeholder="假设触发价（可选）"
                className={`${INPUT_CLS} w-32`}
                aria-label="假设触发价"
              />
              <input
                value={row.note}
                onChange={(e) => setRow(idx, { note: e.target.value })}
                placeholder="备注（可选）"
                className={`${INPUT_CLS} min-w-32 flex-1`}
                aria-label="备注"
              />
              {rows.length > 1 && (
                <button
                  onClick={() => setRows((prev) => prev.filter((_, i) => i !== idx))}
                  aria-label="删除该行"
                  className="flex h-7 w-7 items-center justify-center rounded-lg text-[var(--color-ink-faint)] transition-colors hover:bg-[var(--color-surface2)] hover:text-[var(--color-ink)]"
                >
                  <Trash size={13} />
                </button>
              )}
            </div>
          ))}
          {rows.length < 3 && (
            <button
              onClick={() =>
                setRows((prev) => [
                  ...prev,
                  { line: "custom", direction: "break_below", price: "", note: "", firedPrice: "" },
                ])
              }
              className="text-xs text-[var(--color-accent-strong)] hover:underline"
            >
              + 加一条线（预览同股多线合并推送）
            </button>
          )}
        </div>

        {!ready ? (
          <div className="text-xs text-[var(--color-ink-faint)]">
            {/^\d{6}$/.test(stock.code)
              ? "填写至少一条有效线位后自动生成预览"
              : "先选择要预览的股票"}
          </div>
        ) : loading && !preview ? (
          <div className="text-xs text-[var(--color-ink-faint)]">正在生成预览…</div>
        ) : preview ? (
          <div className="space-y-2">
            <IosNotification title={preview.title} body={preview.body} />
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-[var(--color-ink-faint)]">
              <span>铃声 {preview.sound || "Bark 默认"}</span>
              <span>分组 {preview.group}</span>
              {preview.url ? <span>点击跳转个股页</span> : <span>未配置跳转（APP_BASE_URL）</span>}
              {preview.live ? (
                <span className="tnum">
                  实时 {preview.live.price}
                  {preview.live.change_pct != null
                    ? `（${preview.live.change_pct > 0 ? "+" : ""}${preview.live.change_pct}%）`
                    : ""}
                </span>
              ) : (
                <span>未用实时行情（现价以线位代替）</span>
              )}
              {preview.merged > 1 && <span>合并 {preview.merged} 条线</span>}
            </div>
            <div className="flex items-center gap-3">
              <button
                onClick={sendToPhone}
                disabled={sending}
                className="flex items-center gap-1.5 rounded-lg bg-[var(--color-accent)] px-3.5 py-1.5 text-xs font-medium text-white transition-transform active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-60"
              >
                <DeviceMobileCamera size={14} />
                {sending ? "发送中…" : "发送这条到手机"}
              </button>
              {sendMsg && <span className="text-xs text-[var(--color-ink-soft)]">{sendMsg}</span>}
            </div>
          </div>
        ) : null}

        {err && <ErrorBox message={err} />}
      </div>
    </Card>
  );
}
