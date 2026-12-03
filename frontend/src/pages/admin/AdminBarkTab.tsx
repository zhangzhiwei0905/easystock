import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  BellRinging,
  FloppyDisk,
  Lightning,
  PaperPlaneTilt,
  Trash,
} from "@phosphor-icons/react";
import {
  adminApi,
  type AdminBarkAlertPush,
  type AdminBarkConfigResp,
  type AdminBarkNewsPush,
} from "../../api/admin";
import { ApiError } from "../../api/client";
import { Card, CardHead, ErrorBox, Loading, Pill } from "../../components/ui";

const INPUT_CLS =
  "min-h-11 w-full rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 text-base text-[var(--color-ink)] outline-none transition-colors placeholder:text-[var(--color-ink-faint)] focus:border-[var(--color-accent)] md:text-sm";

const SEGMENT_LABELS: {
  key: keyof AdminBarkAlertPush["segments"];
  label: string;
}[] = [
  { key: "change_pct", label: "现价与涨跌幅%" },
  { key: "next_line", label: "距下一道线" },
  { key: "vol_ratio", label: "量比" },
  { key: "seq_of_day", label: "今日第N次" },
  { key: "limit_flag", label: "涨跌停标注" },
  { key: "note", label: "规则备注" },
];

export default function AdminBarkTab() {
  const [data, setData] = useState<AdminBarkConfigResp | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<string | null>(null);

  // 通道表单
  const [barkKeyInput, setBarkKeyInput] = useState("");
  const [serverUrl, setServerUrl] = useState("https://api.day.app");
  const [appBaseUrl, setAppBaseUrl] = useState("");
  const [ownerUserId, setOwnerUserId] = useState<number | "">("");
  const [alertsEnabled, setAlertsEnabled] = useState(true);

  // 快讯 & 盯盘子配置
  const [newsDraft, setNewsDraft] = useState<AdminBarkNewsPush | null>(null);
  const [alertDraft, setAlertDraft] = useState<AdminBarkAlertPush | null>(null);

  const [saving, setSaving] = useState(false);
  const [testingKind, setTestingKind] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

  const applyResp = useCallback((res: AdminBarkConfigResp) => {
    setData(res);
    setServerUrl(res.channel.server_url || "https://api.day.app");
    setAppBaseUrl(res.channel.app_base_url || "");
    setOwnerUserId(res.channel.owner_user_id ?? "");
    setAlertsEnabled(res.channel.alerts_push_enabled);
    setNewsDraft(res.news_push);
    setAlertDraft(res.alert_push);
    setBarkKeyInput("");
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const res = await adminApi.getBarkConfig();
      applyResp(res);
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "加载 Bark 配置失败");
    } finally {
      setLoading(false);
    }
  }, [applyResp]);

  useEffect(() => {
    void load();
  }, [load]);

  async function saveChannel(clearKey = false) {
    if (saving) return;
    setSaving(true);
    setNotice(null);
    try {
      const channelPayload: Record<string, unknown> = {
        server_url: serverUrl.trim(),
        app_base_url: appBaseUrl.trim(),
        alerts_push_enabled: alertsEnabled,
      };
      if (ownerUserId !== "") {
        channelPayload.owner_user_id = Number(ownerUserId);
      }
      if (clearKey) {
        channelPayload.clear_bark_key = true;
      } else if (barkKeyInput.trim()) {
        channelPayload.bark_key = barkKeyInput.trim();
      }
      const res = await adminApi.saveBarkConfig({ channel: channelPayload });
      applyResp(res);
      setNotice({ ok: true, text: clearKey ? "已清空后台 Bark Key" : "Bark 通道配置已保存" });
    } catch (e) {
      setNotice({ ok: false, text: e instanceof ApiError ? e.message : "保存失败" });
    } finally {
      setSaving(false);
    }
  }

  async function saveAllPushRules() {
    if (saving || !newsDraft || !alertDraft) return;
    setSaving(true);
    setNotice(null);
    try {
      const channelPayload: Record<string, unknown> = {
        server_url: serverUrl.trim(),
        app_base_url: appBaseUrl.trim(),
        alerts_push_enabled: alertsEnabled,
      };
      if (ownerUserId !== "") {
        channelPayload.owner_user_id = Number(ownerUserId);
      }
      if (barkKeyInput.trim()) {
        channelPayload.bark_key = barkKeyInput.trim();
      }
      const res = await adminApi.saveBarkConfig({
        channel: channelPayload,
        news_push: {
          enabled: newsDraft.enabled,
          scope: newsDraft.scope,
          important_only: newsDraft.important_only,
          daily_cap: newsDraft.daily_cap,
          sound: newsDraft.sound,
        },
        alert_push: alertDraft as unknown as Record<string, unknown>,
      });
      applyResp(res);
      setNotice({ ok: true, text: "Bark 通道与推送策略已全部保存并生效" });
    } catch (e) {
      setNotice({ ok: false, text: e instanceof ApiError ? e.message : "保存失败" });
    } finally {
      setSaving(false);
    }
  }

  async function sendTest(kind: "general" | "news" | "alert", sound?: string) {
    if (testingKind) return;
    setTestingKind(kind);
    setNotice(null);
    try {
      const res = await adminApi.testBark({
        bark_key: barkKeyInput.trim() || undefined,
        server_url: serverUrl.trim() || undefined,
        kind,
        sound,
      });
      setNotice({ ok: res.ok, text: res.message });
    } catch (e) {
      setNotice({ ok: false, text: e instanceof ApiError ? e.message : "测试推送失败" });
    } finally {
      setTestingKind(null);
    }
  }

  if (loading) return <Loading label="正在加载 Bark 推送配置" />;
  if (err) return <ErrorBox message={err} />;
  if (!data || !newsDraft || !alertDraft) return null;

  const { channel, sounds, recent_events } = data;

  return (
    <div className="space-y-4">
      {notice && (
        <div
          role="status"
          className={`rounded-lg border px-4 py-2.5 text-xs ${
            notice.ok
              ? "border-[var(--color-down)]/35 bg-[var(--color-down-soft)] text-[var(--color-down)]"
              : "border-[var(--color-up)]/35 bg-[var(--color-up-soft)] text-[var(--color-up)]"
          }`}
        >
          {notice.text}
        </div>
      )}

      {/* 1. 通道与归属绑定 */}
      <Card>
        <CardHead
          title={
            <span className="inline-flex items-center gap-2">
              <BellRinging size={16} className="text-[var(--color-accent-strong)]" />
              <span>Bark 推送通道（仅管理员私享）</span>
            </span>
          }
          desc="前台用户无法看到或触发任何 Bark 推送；后台所有推送严格仅读取下方选定的绑定账号"
          right={
            <Pill tone={channel.has_bark_key ? "down" : "gold"}>
              {channel.has_bark_key
                ? `已配置 (${channel.key_source === "db" ? "后台" : "环境变量"})`
                : "未配置 Key"}
            </Pill>
          }
        />

        <div className="space-y-4 border-t border-[var(--color-line-soft)] px-4 py-4 sm:px-5">
          <div className="grid gap-3 md:grid-cols-2">
            <label className="space-y-1.5">
              <span className="block text-xs text-[var(--color-ink-soft)]">
                Bark Key 或完整推送 URL（可直接粘贴 https://api.day.app/你的Key/）
              </span>
              <input
                value={barkKeyInput}
                onChange={(e) => setBarkKeyInput(e.target.value)}
                placeholder={
                  channel.has_bark_key
                    ? `当前已保存：${channel.bark_key_masked}（留空保持不变）`
                    : "粘贴 Bark Key 或完整 URL"
                }
                className={INPUT_CLS}
              />
            </label>

            <label className="space-y-1.5">
              <span className="block text-xs text-[var(--color-ink-soft)]">
                推送归属前台账号（仅同步与推送该账号的持仓 / 自选）
              </span>
              <select
                value={ownerUserId}
                onChange={(e) =>
                  setOwnerUserId(e.target.value ? Number(e.target.value) : "")
                }
                className={INPUT_CLS}
              >
                {channel.users.length === 0 ? (
                  <option value="">暂无前台注册账号</option>
                ) : (
                  channel.users.map((u) => (
                    <option key={u.id} value={u.id}>
                      {u.username}（{u.holdings_count} 持仓 · {u.group_stock_count} 自选）
                    </option>
                  ))
                )}
              </select>
            </label>

            <label className="space-y-1.5">
              <span className="block text-xs text-[var(--color-ink-soft)]">
                Bark 服务地址（默认官方 api.day.app，支持自建服务）
              </span>
              <input
                value={serverUrl}
                onChange={(e) => setServerUrl(e.target.value)}
                placeholder="https://api.day.app"
                className={INPUT_CLS}
              />
            </label>

            <label className="space-y-1.5">
              <span className="block text-xs text-[var(--color-ink-soft)]">
                推送点击跳转域名（可选，如 https://your.domain）
              </span>
              <input
                value={appBaseUrl}
                onChange={(e) => setAppBaseUrl(e.target.value)}
                placeholder="留空则推送不附带跳转链接"
                className={INPUT_CLS}
              />
            </label>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                disabled={saving}
                onClick={() => void saveChannel(false)}
                className="inline-flex min-h-11 items-center gap-1.5 rounded-lg bg-[var(--color-accent)] px-4 text-xs font-semibold text-white disabled:opacity-50"
              >
                <FloppyDisk size={15} />
                {saving ? "保存中..." : "保存通道配置"}
              </button>
              <button
                type="button"
                disabled={Boolean(testingKind)}
                onClick={() => void sendTest("general")}
                className="inline-flex min-h-11 items-center gap-1.5 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-4 text-xs font-medium text-[var(--color-ink)] hover:border-[var(--color-accent)]/50 disabled:opacity-50"
              >
                <PaperPlaneTilt size={15} />
                {testingKind === "general" ? "发送中..." : "发送测试推送"}
              </button>
            </div>

            {channel.key_source === "db" && channel.has_bark_key && (
              <button
                type="button"
                disabled={saving}
                onClick={() => void saveChannel(true)}
                className="inline-flex min-h-11 items-center gap-1.5 rounded-lg border border-[var(--color-up)]/35 px-3 text-xs text-[var(--color-up)] hover:bg-[var(--color-up-soft)] disabled:opacity-50"
              >
                <Trash size={14} />
                清空后台 Key
              </button>
            )}
          </div>
        </div>
      </Card>

      {/* 2. 持仓快讯 & 盯盘推送策略 */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card>
          <CardHead
            title={
              <span className="inline-flex items-center gap-2">
                <Lightning size={16} className="text-[var(--color-gold)]" />
                <span>持仓快讯推送</span>
              </span>
            }
            desc="命中绑定账号持仓或自选的高优快讯自动推送"
            right={<Pill tone="accent">今日已推 {newsDraft.pushed_today} 条</Pill>}
          />
          <div className="space-y-3 border-t border-[var(--color-line-soft)] px-4 py-4 sm:px-5">
            <label className="flex min-h-10 cursor-pointer items-center justify-between gap-3 rounded-lg border border-[var(--color-line-soft)] bg-[var(--color-surface2)]/60 px-3 py-2">
              <span className="text-sm font-medium text-[var(--color-ink)]">开启持仓快讯推送</span>
              <input
                type="checkbox"
                checked={newsDraft.enabled}
                onChange={(e) =>
                  setNewsDraft((prev) => (prev ? { ...prev, enabled: e.target.checked } : prev))
                }
                className="h-5 w-5 accent-[var(--color-accent)]"
              />
            </label>

            <div className="grid gap-3 sm:grid-cols-2">
              <label className="space-y-1">
                <span className="block text-xs text-[var(--color-ink-faint)]">监控范围</span>
                <select
                  value={newsDraft.scope}
                  onChange={(e) =>
                    setNewsDraft((prev) =>
                      prev
                        ? { ...prev, scope: e.target.value as AdminBarkNewsPush["scope"] }
                        : prev
                    )
                  }
                  className={INPUT_CLS}
                >
                  <option value="holdings">仅当前持仓</option>
                  <option value="all_tracked">持仓 + 全部自选分组</option>
                </select>
              </label>

              <label className="space-y-1">
                <span className="block text-xs text-[var(--color-ink-faint)]">
                  每日上限 (1~30 条)
                </span>
                <input
                  type="number"
                  min={1}
                  max={30}
                  value={newsDraft.daily_cap}
                  onChange={(e) =>
                    setNewsDraft((prev) =>
                      prev ? { ...prev, daily_cap: Math.max(1, Math.min(30, Number(e.target.value) || 10)) } : prev
                    )
                  }
                  className={INPUT_CLS}
                />
              </label>

              <label className="space-y-1">
                <span className="block text-xs text-[var(--color-ink-faint)]">推送铃声</span>
                <select
                  value={newsDraft.sound}
                  onChange={(e) =>
                    setNewsDraft((prev) => (prev ? { ...prev, sound: e.target.value } : prev))
                  }
                  className={INPUT_CLS}
                >
                  {sounds.map((s) => (
                    <option key={s || "default"} value={s}>
                      {s || "默认铃声"}
                    </option>
                  ))}
                </select>
              </label>

              <label className="flex min-h-11 cursor-pointer items-center justify-between gap-2 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 text-xs text-[var(--color-ink-soft)]">
                <span>仅推送要闻/加急</span>
                <input
                  type="checkbox"
                  checked={newsDraft.important_only}
                  onChange={(e) =>
                    setNewsDraft((prev) =>
                      prev ? { ...prev, important_only: e.target.checked } : prev
                    )
                  }
                  className="h-4 w-4 accent-[var(--color-accent)]"
                />
              </label>
            </div>

            <div className="flex flex-wrap gap-2 pt-1">
              <button
                type="button"
                disabled={Boolean(testingKind)}
                onClick={() => void sendTest("news", newsDraft.sound)}
                className="inline-flex min-h-10 items-center gap-1.5 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 text-xs text-[var(--color-ink-soft)] hover:text-[var(--color-ink)] disabled:opacity-50"
              >
                <PaperPlaneTilt size={14} />
                {testingKind === "news" ? "发送中..." : "测试快讯推送"}
              </button>
            </div>
          </div>
        </Card>

        <Card>
          <CardHead
            title={
              <span className="inline-flex items-center gap-2">
                <BellRinging size={16} className="text-[var(--color-up)]" />
                <span>盯盘预警推送</span>
              </span>
            }
            desc="控频防骚扰与推送内容模板"
            right={
              <Link
                to="/alerts"
                className="text-xs font-medium text-[var(--color-accent-strong)] hover:underline"
              >
                前往盯盘看板 →
              </Link>
            }
          />
          <div className="space-y-3 border-t border-[var(--color-line-soft)] px-4 py-4 sm:px-5">
            <label className="flex min-h-10 cursor-pointer items-center justify-between gap-3 rounded-lg border border-[var(--color-line-soft)] bg-[var(--color-surface2)]/60 px-3 py-2">
              <span className="text-sm font-medium text-[var(--color-ink)]">开启盯盘 Bark 推送</span>
              <input
                type="checkbox"
                checked={alertsEnabled}
                onChange={(e) => setAlertsEnabled(e.target.checked)}
                className="h-5 w-5 accent-[var(--color-accent)]"
              />
            </label>

            <div className="grid gap-3 sm:grid-cols-2">
              <label className="space-y-1">
                <span className="block text-xs text-[var(--color-ink-faint)]">触发级别</span>
                <select
                  value={alertDraft.min_severity}
                  onChange={(e) =>
                    setAlertDraft((prev) =>
                      prev ? { ...prev, min_severity: e.target.value } : prev
                    )
                  }
                  className={INPUT_CLS}
                >
                  <option value="all">全部提醒（触及+破位）</option>
                  <option value="break_only">仅破位风险推送</option>
                </select>
              </label>

              <label className="space-y-1">
                <span className="block text-xs text-[var(--color-ink-faint)]">
                  冷却时间 (0~600 秒)
                </span>
                <input
                  type="number"
                  min={0}
                  max={600}
                  value={alertDraft.push_cooldown}
                  onChange={(e) =>
                    setAlertDraft((prev) =>
                      prev
                        ? {
                            ...prev,
                            push_cooldown: Math.max(0, Math.min(600, Number(e.target.value) || 0)),
                          }
                        : prev
                    )
                  }
                  className={INPUT_CLS}
                />
              </label>

              <label className="space-y-1">
                <span className="block text-xs text-[var(--color-ink-faint)]">
                  单股每日上限 (1~10 条)
                </span>
                <input
                  type="number"
                  min={1}
                  max={10}
                  value={alertDraft.push_daily_cap}
                  onChange={(e) =>
                    setAlertDraft((prev) =>
                      prev
                        ? {
                            ...prev,
                            push_daily_cap: Math.max(1, Math.min(10, Number(e.target.value) || 3)),
                          }
                        : prev
                    )
                  }
                  className={INPUT_CLS}
                />
              </label>

              <label className="space-y-1">
                <span className="block text-xs text-[var(--color-ink-faint)]">标题样式</span>
                <select
                  value={alertDraft.title_style}
                  onChange={(e) =>
                    setAlertDraft((prev) =>
                      prev ? { ...prev, title_style: e.target.value } : prev
                    )
                  }
                  className={INPUT_CLS}
                >
                  <option value="compact">简洁标题</option>
                  <option value="with_price">标题附带现价</option>
                </select>
              </label>

              <label className="space-y-1">
                <span className="block text-xs text-[var(--color-ink-faint)]">破位铃声</span>
                <select
                  value={alertDraft.sound_break}
                  onChange={(e) =>
                    setAlertDraft((prev) =>
                      prev ? { ...prev, sound_break: e.target.value } : prev
                    )
                  }
                  className={INPUT_CLS}
                >
                  {sounds.map((s) => (
                    <option key={s || "default"} value={s}>
                      {s || "默认铃声"}
                    </option>
                  ))}
                </select>
              </label>

              <label className="space-y-1">
                <span className="block text-xs text-[var(--color-ink-faint)]">触及/买点铃声</span>
                <select
                  value={alertDraft.sound_touch}
                  onChange={(e) =>
                    setAlertDraft((prev) =>
                      prev ? { ...prev, sound_touch: e.target.value } : prev
                    )
                  }
                  className={INPUT_CLS}
                >
                  {sounds.map((s) => (
                    <option key={s || "default"} value={s}>
                      {s || "默认铃声"}
                    </option>
                  ))}
                </select>
              </label>
            </div>

            <div>
              <span className="mb-1.5 block text-xs text-[var(--color-ink-faint)]">推送正文包含</span>
              <div className="flex flex-wrap gap-2">
                {SEGMENT_LABELS.map(({ key, label }) => (
                  <label
                    key={key}
                    className="inline-flex min-h-9 cursor-pointer items-center gap-1.5 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-2.5 text-xs text-[var(--color-ink-soft)]"
                  >
                    <input
                      type="checkbox"
                      checked={alertDraft.segments[key]}
                      onChange={(e) =>
                        setAlertDraft((prev) =>
                          prev
                            ? {
                                ...prev,
                                segments: { ...prev.segments, [key]: e.target.checked },
                              }
                            : prev
                        )
                      }
                      className="h-3.5 w-3.5 accent-[var(--color-accent)]"
                    />
                    <span>{label}</span>
                  </label>
                ))}
              </div>
            </div>

            <div className="flex flex-wrap gap-2 pt-1">
              <button
                type="button"
                disabled={Boolean(testingKind)}
                onClick={() => void sendTest("alert", alertDraft.sound_break)}
                className="inline-flex min-h-10 items-center gap-1.5 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 text-xs text-[var(--color-ink-soft)] hover:text-[var(--color-ink)] disabled:opacity-50"
              >
                <PaperPlaneTilt size={14} />
                {testingKind === "alert" ? "发送中..." : "测试盯盘推送"}
              </button>
            </div>
          </div>
        </Card>
      </div>

      <div className="flex justify-end">
        <button
          type="button"
          disabled={saving}
          onClick={() => void saveAllPushRules()}
          className="inline-flex min-h-11 w-full items-center justify-center gap-1.5 rounded-lg bg-[var(--color-accent)] px-5 text-sm font-semibold text-white disabled:opacity-50 sm:w-auto"
        >
          <FloppyDisk size={16} />
          {saving ? "保存中..." : "保存全部推送配置"}
        </button>
      </div>

      {/* 3. 最近推送日志 */}
      <Card>
        <CardHead title="最近推送记录" desc="合并展示最近 20 条快讯与盯盘推送事件" />
        {recent_events.length === 0 ? (
          <p className="border-t border-[var(--color-line-soft)] px-5 py-6 text-center text-xs text-[var(--color-ink-faint)]">
            暂无推送记录
          </p>
        ) : (
          <div className="divide-y divide-[var(--color-line-soft)] border-t border-[var(--color-line-soft)]">
            {recent_events.map((ev) => (
              <div
                key={ev.id}
                className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-xs sm:px-5"
              >
                <div className="min-w-0 flex-1 space-y-0.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <Pill tone={ev.kind === "alert" ? "up" : "accent"}>
                      {ev.kind === "alert" ? "盯盘" : "快讯"}
                    </Pill>
                    <span className="font-medium text-[var(--color-ink)]">
                      {ev.name} ({ev.code})
                    </span>
                    <span className="text-[var(--color-ink-faint)]">{ev.detail}</span>
                  </div>
                  <p className="truncate text-[var(--color-ink-soft)]">{ev.title}</p>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  <Pill tone={ev.delivered ? "down" : "default"}>
                    {ev.delivered ? "已送达" : "未外呼"}
                  </Pill>
                  <span className="tnum text-[var(--color-ink-faint)]">{ev.created_at}</span>
                </div>
              </div>
            ))}
          </div>
        )}
      </Card>
    </div>
  );
}
