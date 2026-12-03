import { useCallback, useEffect, useState } from "react";
import { Key, SignOut, UserPlus } from "@phosphor-icons/react";
import { adminApi } from "../../api/admin";
import { ApiError } from "../../api/client";
import { Card, CardHead, ErrorBox, Loading, Pill } from "../../components/ui";

export default function AdminSecurityTab({ onUpdated }: { onUpdated?: () => void }) {
  const [regEnabled, setRegEnabled] = useState(true);
  const [pwSource, setPwSource] = useState("");
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<string | null>(null);

  const [oldPw, setOldPw] = useState("");
  const [newPw, setNewPw] = useState("");
  const [confirmPw, setConfirmPw] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const res = await adminApi.getSecurity();
      setRegEnabled(res.registration_enabled);
      setPwSource(res.password_source);
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "加载安全设置失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  async function toggleRegistration() {
    if (busy) return;
    setBusy(true);
    setNotice(null);
    try {
      const res = await adminApi.setRegistration(!regEnabled);
      setRegEnabled(res.registration_enabled);
      setNotice({
        ok: true,
        text: res.registration_enabled ? "已开启新用户自助注册" : "已关闭新用户自助注册",
      });
      onUpdated?.();
    } catch (e) {
      setNotice({ ok: false, text: e instanceof ApiError ? e.message : "更新失败" });
    } finally {
      setBusy(false);
    }
  }

  async function handleChangePassword(e: React.FormEvent) {
    e.preventDefault();
    if (busy) return;
    if (newPw.length < 6) {
      setNotice({ ok: false, text: "新密码至少需要 6 位" });
      return;
    }
    if (newPw !== confirmPw) {
      setNotice({ ok: false, text: "两次输入的新密码不一致" });
      return;
    }
    setBusy(true);
    setNotice(null);
    try {
      await adminApi.changePassword(oldPw, newPw);
      setOldPw("");
      setNewPw("");
      setConfirmPw("");
      setPwSource("db");
      setNotice({ ok: true, text: "管理员密码已更新，其余已登录后台设备已强制下线" });
    } catch (e) {
      setNotice({ ok: false, text: e instanceof ApiError ? e.message : "修改密码失败" });
    } finally {
      setBusy(false);
    }
  }

  async function handleLogoutAll() {
    if (busy) return;
    setBusy(true);
    setNotice(null);
    try {
      await adminApi.logoutAll();
      setNotice({ ok: true, text: "已注销其他所有管理员会话" });
    } catch (e) {
      setNotice({ ok: false, text: e instanceof ApiError ? e.message : "操作失败" });
    } finally {
      setBusy(false);
    }
  }

  if (loading) return <Loading label="正在加载安全设置" />;
  if (err) return <ErrorBox message={err} />;

  return (
    <div className="space-y-4">
      <Card>
        <CardHead
          title={
            <span className="inline-flex items-center gap-2">
              <UserPlus size={16} className="text-[var(--color-accent-strong)]" />
              <span>新用户注册开关</span>
            </span>
          }
          desc="关闭后，未登录访客仍可浏览公开行情、快讯与日报，但无法注册新账号"
          right={
            <Pill tone={regEnabled ? "down" : "up"}>
              {regEnabled ? "当前开放注册" : "已关闭注册"}
            </Pill>
          }
        />
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[var(--color-line-soft)] px-4 py-3.5 sm:px-5">
          <span className="text-xs text-[var(--color-ink-soft)]">
            {regEnabled ? "允许任意访客在前台自助注册新账号" : "仅允许已有账号登录，暂停新用户注册"}
          </span>
          <button
            type="button"
            disabled={busy}
            onClick={toggleRegistration}
            className={`min-h-9 rounded-lg border px-4 text-xs font-medium transition-colors ${
              regEnabled
                ? "border-[var(--color-up)]/40 bg-[var(--color-up-soft)] text-[var(--color-up)]"
                : "border-[var(--color-down)]/40 bg-[var(--color-down-soft)] text-[var(--color-down)]"
            }`}
          >
            {regEnabled ? "关闭新用户注册" : "恢复开放注册"}
          </button>
        </div>
      </Card>

      <Card>
        <CardHead
          title={
            <span className="inline-flex items-center gap-2">
              <Key size={16} className="text-[var(--color-gold)]" />
              <span>管理员密码与会话安全</span>
            </span>
          }
          desc={`当前密码来源：${pwSource === "db" ? "后台已修改（库内加密存储）" : "环境变量 ADMIN_PASSWORD"}`}
          right={
            <button
              type="button"
              disabled={busy}
              onClick={handleLogoutAll}
              className="inline-flex min-h-8 items-center gap-1.5 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 text-xs text-[var(--color-ink-soft)] hover:text-[var(--color-ink)]"
            >
              <SignOut size={14} />
              <span>踢出其他后台会话</span>
            </button>
          }
        />
        <form onSubmit={handleChangePassword} className="space-y-3 border-t border-[var(--color-line-soft)] px-4 py-4 sm:px-5">
          <div className="grid gap-3 md:grid-cols-3">
            <input
              type="password"
              value={oldPw}
              onChange={(e) => setOldPw(e.target.value)}
              placeholder="当前密码"
              autoComplete="current-password"
              className="h-10 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 text-sm text-[var(--color-ink)] focus:border-[var(--color-accent)] focus:outline-none"
            />
            <input
              type="password"
              value={newPw}
              onChange={(e) => setNewPw(e.target.value)}
              placeholder="新密码（至少 6 位）"
              autoComplete="new-password"
              className="h-10 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 text-sm text-[var(--color-ink)] focus:border-[var(--color-accent)] focus:outline-none"
            />
            <input
              type="password"
              value={confirmPw}
              onChange={(e) => setConfirmPw(e.target.value)}
              placeholder="再次输入新密码"
              autoComplete="new-password"
              className="h-10 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 text-sm text-[var(--color-ink)] focus:border-[var(--color-accent)] focus:outline-none"
            />
          </div>

          {notice && (
            <p
              className={`rounded-lg border px-3 py-2 text-xs ${
                notice.ok
                  ? "border-[var(--color-down)]/35 bg-[var(--color-down-soft)] text-[var(--color-down)]"
                  : "border-[var(--color-up)]/35 bg-[var(--color-up-soft)] text-[var(--color-up)]"
              }`}
            >
              {notice.text}
            </p>
          )}

          <div className="flex justify-end">
            <button
              type="submit"
              disabled={busy || !oldPw || !newPw || !confirmPw}
              className="min-h-9 rounded-lg bg-[var(--color-accent)] px-4 text-xs font-medium text-white disabled:cursor-not-allowed disabled:opacity-45"
            >
              {busy ? "提交中..." : "更新管理员密码"}
            </button>
          </div>
        </form>
      </Card>
    </div>
  );
}
