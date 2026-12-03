import { useEffect, useState } from "react";
import { ArrowsClockwise, FloppyDisk } from "@phosphor-icons/react";
import { api, ApiError } from "../../api/client";
import { useFetch } from "../../lib/useFetch";
import { Card, CardHead, ErrorBox } from "../../components/ui";

/** GET/PUT /api/alerts/settings 的配置结构（后端 DEFAULT_SETTINGS 同构） */
export interface AlertSettings {
  segments: {
    change_pct: boolean;
    next_line: boolean;
    vol_ratio: boolean;
    seq_of_day: boolean;
    limit_flag: boolean;
    note: boolean;
  };
  title_style: string; // compact | with_price
  sound_break: string; // "" = Bark 默认铃声
  sound_touch: string;
  push_cooldown: number; // 秒
  push_daily_cap: number; // 条
  min_severity: string; // all | break_only
}

interface SettingsResp {
  settings: AlertSettings;
  sounds: string[];
  defaults: AlertSettings;
}

const SEGMENT_META: { key: keyof AlertSettings["segments"]; label: string; desc: string }[] = [
  { key: "change_pct", label: "现价（涨跌幅%）", desc: "现价 9.90（-2.1%）" },
  { key: "next_line", label: "距下一道线", desc: "距减仓线 -4.0%" },
  { key: "vol_ratio", label: "量比", desc: "量比 1.8" },
  { key: "seq_of_day", label: "今日第N次", desc: "今日第2次" },
  { key: "limit_flag", label: "涨跌停标注", desc: "已跌停" },
  { key: "note", label: "规则备注", desc: "备注 跌破先减" },
];

const SELECT_CLS =
  "rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] px-2.5 py-1.5 text-sm text-[var(--color-ink)] outline-none transition-colors focus:border-[var(--color-accent)]";

/**
 * 推送设置（V2 全局一套模板）：段落开关 / 标题风格 / 铃声 / 防骚扰 / 级别过滤。
 * 保存成功后 onSaved 通知父级（预览卡片随之重拉，所见即所得）。
 */
export default function PushSettingsCard({ onSaved }: { onSaved: () => void }) {
  const state = useFetch<SettingsResp>("/api/alerts/settings");
  const [draft, setDraft] = useState<AlertSettings | null>(null);
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");

  // 服务端数据到达/刷新时同步草稿（未保存改动会被覆盖——保存后才算数）
  useEffect(() => {
    if (state.data) setDraft(state.data.settings);
  }, [state.data]);

  if (state.loading && !state.data) return null;
  if (state.error && !state.data) return <ErrorBox message={state.error} />;
  if (!draft || !state.data) return null;

  const sounds = state.data.sounds;
  const dirty = JSON.stringify(draft) !== JSON.stringify(state.data.settings);

  function patch(updates: Partial<AlertSettings>) {
    setDraft((d) => (d ? { ...d, ...updates } : d));
    setMsg("");
  }

  function patchSegment(key: keyof AlertSettings["segments"], value: boolean) {
    setDraft((d) => (d ? { ...d, segments: { ...d.segments, [key]: value } } : d));
    setMsg("");
  }

  async function save(payload: AlertSettings) {
    if (saving) return;
    setSaving(true);
    try {
      await api.put<{ ok: boolean; settings: AlertSettings }>(
        "/api/alerts/settings", payload);
      setErr("");
      setMsg("已保存，推送与预览即时生效");
      onSaved();
      void state.reload();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card>
      <CardHead
        title="推送设置"
        desc="全局一套模板：改完保存，盘中推送与下方预览即时生效（默认值 = 既有行为）"
        right={
          <div className="flex items-center gap-2">
            <button
              onClick={() => save(state.data!.defaults)}
              disabled={saving}
              title="全部恢复默认值"
              className="flex items-center gap-1 rounded-lg border border-[var(--color-line)] px-3 py-1.5 text-xs font-medium text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-accent)]/50 hover:text-[var(--color-ink)] disabled:opacity-50"
            >
              <ArrowsClockwise size={13} />
              恢复默认
            </button>
            <button
              onClick={() => save(draft)}
              disabled={saving || !dirty}
              className="flex items-center gap-1 rounded-lg bg-[var(--color-accent)] px-3 py-1.5 text-xs font-medium text-white transition-transform active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-50"
            >
              <FloppyDisk size={13} />
              {saving ? "保存中…" : "保存"}
            </button>
          </div>
        }
      />
      <div className="space-y-4 border-t border-[var(--color-line-soft)] px-5 py-4">
        <div>
          <div className="mb-2 text-xs font-medium text-[var(--color-ink-faint)]">
            正文段落（推送里显示哪些信息）
          </div>
          <div className="grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-3">
            {SEGMENT_META.map((seg) => (
              <label key={seg.key} className="flex cursor-pointer items-center gap-2">
                <input
                  type="checkbox"
                  checked={draft.segments[seg.key]}
                  onChange={(e) => patchSegment(seg.key, e.target.checked)}
                  className="h-4 w-4 accent-[var(--color-accent)]"
                />
                <span className="text-sm text-[var(--color-ink)]">{seg.label}</span>
                <span className="tnum text-xs text-[var(--color-ink-faint)]">{seg.desc}</span>
              </label>
            ))}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-x-6 gap-y-3 border-t border-[var(--color-line-soft)] pt-3">
          <label className="flex items-center gap-2 text-sm">
            <span className="text-[var(--color-ink-soft)]">标题风格</span>
            <select
              value={draft.title_style}
              onChange={(e) => patch({ title_style: e.target.value })}
              className={SELECT_CLS}
            >
              <option value="compact">紧凑（⚠️ 平安银行 跌破最后一道线）</option>
              <option value="with_price">带现价（… 跌破最后一道线 @9.90）</option>
            </select>
          </label>
          <label className="flex items-center gap-2 text-sm">
            <span className="text-[var(--color-ink-soft)]">跌破提醒铃声</span>
            <select
              value={draft.sound_break}
              onChange={(e) => patch({ sound_break: e.target.value })}
              className={SELECT_CLS}
            >
              {sounds.map((s) => (
                <option key={s} value={s}>
                  {s === "" ? "Bark 默认" : s}
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-2 text-sm">
            <span className="text-[var(--color-ink-soft)]">到价提醒铃声</span>
            <select
              value={draft.sound_touch}
              onChange={(e) => patch({ sound_touch: e.target.value })}
              className={SELECT_CLS}
            >
              {sounds.map((s) => (
                <option key={s} value={s}>
                  {s === "" ? "Bark 默认" : s}
                </option>
              ))}
            </select>
          </label>
        </div>

        <div className="flex flex-wrap items-center gap-x-6 gap-y-3 border-t border-[var(--color-line-soft)] pt-3">
          <label className="flex items-center gap-2 text-sm">
            <span className="text-[var(--color-ink-soft)]">推送冷却</span>
            <input
              type="number"
              min={0}
              max={600}
              value={draft.push_cooldown}
              onChange={(e) => patch({ push_cooldown: Number(e.target.value) })}
              className="tnum w-20 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] px-2.5 py-1.5 text-sm text-[var(--color-ink)] outline-none focus:border-[var(--color-accent)]"
            />
            <span className="text-xs text-[var(--color-ink-faint)]">秒（同股最小间隔，减仓/卖出除外）</span>
          </label>
          <label className="flex items-center gap-2 text-sm">
            <span className="text-[var(--color-ink-soft)]">单股日上限</span>
            <input
              type="number"
              min={1}
              max={10}
              value={draft.push_daily_cap}
              onChange={(e) => patch({ push_daily_cap: Number(e.target.value) })}
              className="tnum w-16 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] px-2.5 py-1.5 text-sm text-[var(--color-ink)] outline-none focus:border-[var(--color-accent)]"
            />
            <span className="text-xs text-[var(--color-ink-faint)]">条（减仓/卖出提醒仍会推）</span>
          </label>
          <label className="flex items-center gap-2 text-sm">
            <span className="text-[var(--color-ink-soft)]">推送级别</span>
            <select
              value={draft.min_severity}
              onChange={(e) => patch({ min_severity: e.target.value })}
              className={SELECT_CLS}
            >
              <option value="all">全部（跌破 + 到价都推）</option>
              <option value="break_only">仅跌破类（到价只落库不打扰）</option>
            </select>
          </label>
        </div>

        {err && <ErrorBox message={err} />}
        {!err && msg && <div className="text-xs text-[var(--color-up)]">{msg}</div>}
      </div>
    </Card>
  );
}
