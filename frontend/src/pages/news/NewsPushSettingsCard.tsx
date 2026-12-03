import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  BellRinging,
  CaretDown,
  CaretUp,
  FloppyDisk,
  PaperPlaneTilt,
} from "@phosphor-icons/react";
import { api, ApiError } from "../../api/client";
import { Card, Pill } from "../../components/ui";

type PushScope = "holdings" | "holdings_and_watchlist" | "all_tracked";

interface NewsPushSettings {
  enabled: boolean;
  scope: PushScope;
  important_only: boolean;
  daily_cap: number;
  sound: string;
}

interface PushEvent {
  id: number;
  stock_code: string;
  stock_name: string;
  title: string;
  source_label: string;
  delivered: boolean;
  created_at: string;
}

interface PushSettingsResp {
  settings: NewsPushSettings;
  bark_configured: boolean;
  pushed_today: number;
  recent_events: PushEvent[];
  sounds: string[];
}

const SCOPE_LABELS: { value: PushScope; label: string }[] = [
  { value: "holdings", label: "仅当前持仓" },
  { value: "holdings_and_watchlist", label: "持仓 + 明日关注" },
  { value: "all_tracked", label: "持仓 + 明日关注 + 自选" },
];

export default function NewsPushSettingsCard({ loggedIn }: { loggedIn: boolean }) {
  const [expanded, setExpanded] = useState(false);
  const [loading, setLoading] = useState(false);
  const [data, setData] = useState<PushSettingsResp | null>(null);
  const [draft, setDraft] = useState<NewsPushSettings | null>(null);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

  const loadSettings = useCallback(async () => {
    if (!loggedIn) return;
    setLoading(true);
    try {
      const resp = await api.get<PushSettingsResp>("/api/news/push/settings");
      setData(resp);
      setDraft(resp.settings);
    } catch (e) {
      const msg = e instanceof ApiError ? e.message : "加载推送设置失败";
      setNotice({ ok: false, text: msg });
    } finally {
      setLoading(false);
    }
  }, [loggedIn]);

  useEffect(() => {
    if (loggedIn && expanded && !data) {
      loadSettings();
    }
    if (!loggedIn) {
      setData(null);
      setDraft(null);
    }
  }, [loggedIn, expanded, data, loadSettings]);

  async function handleSave() {
    if (!draft || saving) return;
    setSaving(true);
    setNotice(null);
    try {
      const resp = await api.put<{ ok: boolean; settings: NewsPushSettings }>(
        "/api/news/push/settings",
        draft
      );
      setDraft(resp.settings);
      setData((prev) => (prev ? { ...prev, settings: resp.settings } : prev));
      setNotice({ ok: true, text: "快讯推送配置已保存" });
    } catch (e) {
      const msg = e instanceof ApiError ? e.message : "保存失败";
      setNotice({ ok: false, text: msg });
    } finally {
      setSaving(false);
    }
  }

  async function handleTestPush() {
    if (testing) return;
    setTesting(true);
    setNotice(null);
    try {
      const resp = await api.post<{ ok: boolean; message: string }>("/api/news/push/test");
      setNotice({ ok: resp.ok, text: resp.message });
    } catch (e) {
      const msg = e instanceof ApiError ? e.message : "发送测试推送失败";
      setNotice({ ok: false, text: msg });
    } finally {
      setTesting(false);
    }
  }

  const dirty = Boolean(data && draft && JSON.stringify(draft) !== JSON.stringify(data.settings));

  return (
    <Card>
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        aria-expanded={expanded}
        className="flex w-full items-center justify-between gap-3 px-4 py-3.5 text-left transition-colors hover:bg-[var(--color-surface2)]/60 sm:px-5"
      >
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <BellRinging size={16} className="text-[var(--color-gold)]" />
            <span className="text-[15px] font-semibold text-[var(--color-ink)]">
              持仓快讯推送
            </span>
            {loggedIn && data && (
              <Pill tone={data.settings.enabled ? "down" : "default"}>
                {data.settings.enabled ? "已开启" : "未开启"}
              </Pill>
            )}
          </div>
          <p className="mt-0.5 text-xs text-[var(--color-ink-faint)]">
            命中持仓或关注标的重要快讯时通过 Bark 手机提醒
          </p>
        </div>
        <span className="shrink-0 text-[var(--color-ink-faint)]">
          {expanded ? <CaretUp size={16} /> : <CaretDown size={16} />}
        </span>
      </button>

      {expanded && (
        <div className="space-y-3 border-t border-[var(--color-line-soft)] px-4 py-3.5 sm:px-5">
          {!loggedIn ? (
            <div className="space-y-2 text-xs leading-5 text-[var(--color-ink-soft)]">
              <p>登录后可开启持仓与自选股的 Bark 实时快讯推送，并查看今日推送记录。</p>
              <Link
                to="/portfolio"
                className="inline-flex items-center rounded-lg border border-[var(--color-accent)]/40 bg-[var(--color-accent-soft)] px-3 py-1.5 font-medium text-[var(--color-accent-strong)]"
              >
                前往登录
              </Link>
            </div>
          ) : loading && !draft ? (
            <p className="text-xs text-[var(--color-ink-faint)]">加载配置中...</p>
          ) : draft && data ? (
            <>
              {!data.bark_configured && (
                <div className="rounded-lg border border-[var(--color-gold)]/35 bg-[var(--color-gold-soft)] px-3 py-2 text-xs text-[var(--color-gold)]">
                  服务端暂未配置 BARK_KEY，推送仅记录日志，不会真正下发到手机。
                </div>
              )}

              <label className="flex cursor-pointer items-center justify-between gap-2 text-xs font-medium text-[var(--color-ink)]">
                <span>启用持仓快讯推送</span>
                <input
                  type="checkbox"
                  checked={draft.enabled}
                  onChange={(e) => setDraft({ ...draft, enabled: e.target.checked })}
                  className="h-4 w-4 accent-[var(--color-accent)]"
                />
              </label>

              <label className="flex cursor-pointer items-center justify-between gap-2 text-xs text-[var(--color-ink-soft)]">
                <span>仅推送标红要闻（推荐，防刷屏）</span>
                <input
                  type="checkbox"
                  checked={draft.important_only}
                  onChange={(e) => setDraft({ ...draft, important_only: e.target.checked })}
                  className="h-4 w-4 accent-[var(--color-accent)]"
                />
              </label>

              <div className="space-y-1">
                <label className="block text-xs text-[var(--color-ink-faint)]">监听股票范围</label>
                <select
                  value={draft.scope}
                  onChange={(e) => setDraft({ ...draft, scope: e.target.value as PushScope })}
                  className="h-9 w-full rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-2.5 text-xs text-[var(--color-ink)] focus:border-[var(--color-accent)] focus:outline-none"
                >
                  {SCOPE_LABELS.map((item) => (
                    <option key={item.value} value={item.value}>
                      {item.label}
                    </option>
                  ))}
                </select>
              </div>

              <div className="grid grid-cols-2 gap-2.5">
                <div className="space-y-1">
                  <label className="block text-xs text-[var(--color-ink-faint)]">
                    每日上限（条）
                  </label>
                  <input
                    type="number"
                    min={1}
                    max={30}
                    value={draft.daily_cap}
                    onChange={(e) => {
                      const val = Math.max(1, Math.min(30, Number(e.target.value) || 1));
                      setDraft({ ...draft, daily_cap: val });
                    }}
                    className="tnum h-9 w-full rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-2.5 text-xs text-[var(--color-ink)] focus:border-[var(--color-accent)] focus:outline-none"
                  />
                </div>
                <div className="space-y-1">
                  <label className="block text-xs text-[var(--color-ink-faint)]">Bark 铃声</label>
                  <select
                    value={draft.sound}
                    onChange={(e) => setDraft({ ...draft, sound: e.target.value })}
                    className="h-9 w-full rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-2.5 text-xs text-[var(--color-ink)] focus:border-[var(--color-accent)] focus:outline-none"
                  >
                    {data.sounds.map((s) => (
                      <option key={s || "default"} value={s}>
                        {s || "默认铃声"}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                <span className="tnum text-[11px] text-[var(--color-ink-faint)]">
                  今日已推送 {data.pushed_today} / {draft.daily_cap} 条
                </span>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={testing}
                    onClick={handleTestPush}
                    className="inline-flex min-h-8 items-center gap-1 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-2.5 text-xs text-[var(--color-ink-soft)] hover:text-[var(--color-ink)] disabled:opacity-50"
                  >
                    <PaperPlaneTilt size={13} />
                    <span>{testing ? "发送中" : "测试推送"}</span>
                  </button>
                  <button
                    type="button"
                    disabled={saving || !dirty}
                    onClick={handleSave}
                    className="inline-flex min-h-8 items-center gap-1 rounded-lg bg-[var(--color-accent)] px-3 text-xs font-medium text-white disabled:cursor-not-allowed disabled:opacity-45"
                  >
                    <FloppyDisk size={13} />
                    <span>{saving ? "保存中" : "保存配置"}</span>
                  </button>
                </div>
              </div>

              {notice && (
                <p
                  className={`rounded-lg px-3 py-2 text-xs ${
                    notice.ok
                      ? "border border-[var(--color-down)]/30 bg-[var(--color-down-soft)] text-[var(--color-down)]"
                      : "border border-[var(--color-up)]/30 bg-[var(--color-up-soft)] text-[var(--color-up)]"
                  }`}
                >
                  {notice.text}
                </p>
              )}

              {data.recent_events.length > 0 && (
                <div className="space-y-1.5 border-t border-[var(--color-line-soft)] pt-2.5">
                  <p className="text-xs font-medium text-[var(--color-ink-soft)]">最近推送记录</p>
                  <ul className="space-y-1.5">
                    {data.recent_events.slice(0, 5).map((ev) => (
                      <li
                        key={ev.id}
                        className="rounded border border-[var(--color-line-soft)] bg-[var(--color-surface2)]/60 px-2.5 py-1.5 text-[11px]"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-medium text-[var(--color-ink)]">
                            {ev.stock_name}({ev.stock_code})
                          </span>
                          <span className={ev.delivered ? "text-[var(--color-down)]" : "text-[var(--color-ink-faint)]"}>
                            {ev.delivered ? "已送达" : "未送达"} · {ev.created_at.slice(11, 16)}
                          </span>
                        </div>
                        <p className="mt-0.5 line-clamp-1 text-[var(--color-ink-faint)]">{ev.title}</p>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </>
          ) : null}
        </div>
      )}
    </Card>
  );
}
