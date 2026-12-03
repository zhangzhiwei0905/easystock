/** 个人账号中心弹窗：修改聊天室昵称、绑定手机/邮箱/Linux.do 及退出登录。 */
import { useEffect, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { CheckCircle, SignOut, UserCircle, X } from "@phosphor-icons/react";
import {
  ACCOUNT_MERGED_EVENT,
  ApiError,
  authApi,
  clearToken,
  clearUsername,
  getToken,
  setDisplayName,
  setUsername,
  type AuthProviders,
} from "../api/client";
import { clearFetchCache } from "../lib/useFetch";
import { showToast } from "../lib/toast";
import { useChatDanmaku } from "./ChatDanmakuProvider";
import LinuxDoIcon from "./LinuxDoIcon";

export default function AccountSettingsModal({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const { enabled, profile, refreshProfile, dmMode, setDmMode } = useChatDanmaku();
  const [providers, setProviders] = useState<AuthProviders | null>(null);

  const [nickname, setNickname] = useState("");
  const [nickBusy, setNickBusy] = useState(false);

  const [phoneInput, setPhoneInput] = useState("");
  const [phoneCode, setPhoneCode] = useState("");
  const [phoneCooldown, setPhoneCooldown] = useState(0);
  const [phoneBusy, setPhoneBusy] = useState(false);

  const [emailInput, setEmailInput] = useState("");
  const [emailCode, setEmailCode] = useState("");
  const [emailCooldown, setEmailCooldown] = useState(0);
  const [emailBusy, setEmailBusy] = useState(false);

  const [notice, setNotice] = useState("");
  const [err, setErr] = useState("");

  useEffect(() => {
    if (!open || !enabled) return;
    setNotice("");
    setErr("");
    void refreshProfile();
    void authApi.providers().then(setProviders).catch(() => {});
  }, [open, enabled, refreshProfile]);

  useEffect(() => {
    if (profile) {
      setNickname(profile.display_name || profile.username);
    }
  }, [profile]);

  useEffect(() => {
    if (phoneCooldown <= 0 && emailCooldown <= 0) return;
    const t = window.setInterval(() => {
      setPhoneCooldown((v) => (v > 0 ? v - 1 : 0));
      setEmailCooldown((v) => (v > 0 ? v - 1 : 0));
    }, 1000);
    return () => window.clearInterval(t);
  }, [phoneCooldown, emailCooldown]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!enabled) return null;

  async function saveNickname(e: React.FormEvent) {
    e.preventDefault();
    if (!nickname.trim() || nickBusy) return;
    setNickBusy(true);
    setErr("");
    setNotice("");
    try {
      const r = await authApi.updateProfile(nickname.trim());
      setDisplayName(r.display_name);
      await refreshProfile();
      setNotice("昵称已更新，聊天室和弹幕将立即使用新昵称");
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "昵称更新失败");
    } finally {
      setNickBusy(false);
    }
  }

  async function sendBindPhoneOtp() {
    if (!phoneInput.trim() || phoneCooldown > 0 || phoneBusy) return;
    setPhoneBusy(true);
    setErr("");
    setNotice("");
    try {
      const res = await authApi.smsSend(phoneInput.trim(), "bind");
      setPhoneCooldown(60);
      setNotice(
        res.dev_code
          ? `开发模式测试验证码：${res.dev_code}`
          : "绑定短信验证码已发送，请注意查收"
      );
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "验证码发送失败");
    } finally {
      setPhoneBusy(false);
    }
  }

  async function submitBindPhone(e: React.FormEvent) {
    e.preventDefault();
    if (!phoneInput.trim() || !phoneCode.trim() || phoneBusy) return;
    setPhoneBusy(true);
    setErr("");
    setNotice("");
    try {
      const res = await authApi.bindPhone(phoneInput.trim(), phoneCode.trim());
      if (res.merged) {
        clearFetchCache();
        setUsername(res.profile.username);
        setDisplayName(res.profile.display_name);
        window.dispatchEvent(new Event(ACCOUNT_MERGED_EVENT));
      }
      await refreshProfile();
      setPhoneInput("");
      setPhoneCode("");
      const msg = res.merged
        ? "绑定成功，已自动合并原有账号数据为同一账号"
        : "手机号绑定成功，后续可直接用短信验证码登录当前账号";
      setNotice(msg);
      showToast(res.merged ? "已绑定手机并自动合并原账号" : "手机号绑定成功", "success");
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "手机号绑定失败");
    } finally {
      setPhoneBusy(false);
    }
  }

  async function sendBindEmailOtp() {
    if (!emailInput.trim() || emailCooldown > 0 || emailBusy) return;
    setEmailBusy(true);
    setErr("");
    setNotice("");
    try {
      const res = await authApi.emailSend(emailInput.trim(), "bind");
      setEmailCooldown(60);
      setNotice(
        res.dev_code
          ? `开发模式邮箱验证码：${res.dev_code}`
          : "绑定验证码已发往你的邮箱，请注意查收"
      );
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "邮件发送失败");
    } finally {
      setEmailBusy(false);
    }
  }

  async function submitBindEmail(e: React.FormEvent) {
    e.preventDefault();
    if (!emailInput.trim() || !emailCode.trim() || emailBusy) return;
    setEmailBusy(true);
    setErr("");
    setNotice("");
    try {
      const res = await authApi.bindEmail(emailInput.trim(), emailCode.trim());
      if (res.merged) {
        clearFetchCache();
        setUsername(res.profile.username);
        setDisplayName(res.profile.display_name);
        window.dispatchEvent(new Event(ACCOUNT_MERGED_EVENT));
      }
      await refreshProfile();
      setEmailInput("");
      setEmailCode("");
      const msg = res.merged
        ? "绑定成功，已自动合并原有账号数据为同一账号"
        : "邮箱绑定成功，后续可直接用邮箱验证码登录当前账号";
      setNotice(msg);
      showToast(res.merged ? "已绑定邮箱并自动合并原账号" : "邮箱绑定成功", "success");
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "邮箱绑定失败");
    } finally {
      setEmailBusy(false);
    }
  }

  async function handleLogout() {
    try {
      await authApi.logout();
    } catch {
      /* 忽略过期会话 */
    }
    clearToken();
    clearUsername();
    clearFetchCache();
    showToast("已退出登录", "info");
    onClose();
  }

  const inputCls =
    "h-9 min-w-0 flex-1 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 text-xs text-[var(--color-ink)] placeholder:text-[var(--color-ink-faint)] focus:border-[var(--color-ink)] focus:bg-[var(--color-surface)] focus:outline-none";

  return (
    <AnimatePresence>
      {open && (
        <div
          className="fixed inset-0 z-60 flex items-center justify-center p-4"
          role="dialog"
          aria-modal="true"
          aria-label="账号与安全设置"
        >
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.16 }}
            className="absolute inset-0 bg-black/50 backdrop-blur-xs"
            onClick={onClose}
          />
          <motion.div
            initial={{ opacity: 0, y: 12, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 12, scale: 0.98 }}
            transition={{ duration: 0.18 }}
            className="relative flex max-h-[88dvh] w-full max-w-lg flex-col overflow-hidden rounded-xl border border-[var(--color-line)] bg-[var(--color-surface)] shadow-[var(--shadow-popover)]"
          >
            <div className="flex items-center justify-between border-b border-[var(--color-line-soft)] px-5 py-3.5">
              <div className="flex items-center gap-2">
                <UserCircle size={20} className="text-[var(--color-ink)]" />
                <div>
                  <h2 className="text-sm font-semibold text-[var(--color-ink)]">账号与偏好设置</h2>
                  <p className="text-[11px] text-[var(--color-ink-faint)]">
                    账号标识：{profile?.username || "—"}
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={onClose}
                aria-label="关闭账号设置"
                className="grid h-8 w-8 place-items-center rounded-full text-[var(--color-ink-soft)] hover:bg-[var(--color-surface2)] hover:text-[var(--color-ink)]"
              >
                <X size={16} />
              </button>
            </div>

            <div className="flex-1 space-y-5 overflow-y-auto px-5 py-4">
              {err && (
                <div className="rounded-lg border border-[var(--color-up)]/35 bg-[var(--color-up-soft)] px-3 py-2 text-xs text-[var(--color-up)]">
                  {err}
                </div>
              )}
              {notice && (
                <div className="rounded-lg border border-[var(--color-down)]/35 bg-[var(--color-down-soft)] px-3 py-2 text-xs text-[var(--color-down)]">
                  {notice}
                </div>
              )}

              {/* 昵称设置 */}
              <section className="space-y-2">
                <h3 className="text-xs font-semibold text-[var(--color-ink)]">展示昵称（聊天室 & 弹幕）</h3>
                <form onSubmit={saveNickname} className="flex items-center gap-2">
                  <input
                    type="text"
                    value={nickname}
                    onChange={(e) => setNickname(e.target.value)}
                    maxLength={24}
                    placeholder="输入 1-24 字昵称"
                    className={inputCls}
                  />
                  <button
                    type="submit"
                    disabled={nickBusy || !nickname.trim()}
                    className="h-9 rounded-full bg-[var(--color-ink)] px-4 text-xs font-medium text-[var(--color-bg)] disabled:opacity-45"
                  >
                    {nickBusy ? "保存中" : "保存昵称"}
                  </button>
                </form>
              </section>

              {/* 弹幕偏好（手机端也可在这里切换） */}
              <section className="space-y-2 border-t border-[var(--color-line-soft)] pt-4">
                <h3 className="text-xs font-semibold text-[var(--color-ink)]">弹幕展示模式</h3>
                <div className="inline-flex rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] p-1">
                  {(
                    [
                      { key: "ribbon", label: "顶条轨道" },
                      { key: "float", label: "飘屏2轨" },
                      { key: "off", label: "关闭" },
                    ] as const
                  ).map((item) => (
                    <button
                      key={item.key}
                      type="button"
                      onClick={() => setDmMode(item.key)}
                      className={`rounded-full px-3.5 py-1 text-xs font-medium transition-colors ${
                        dmMode === item.key
                          ? "bg-[var(--color-ink)] text-[var(--color-bg)]"
                          : "text-[var(--color-ink-soft)] hover:text-[var(--color-ink)]"
                      }`}
                    >
                      {item.label}
                    </button>
                  ))}
                </div>
              </section>

              {/* 账号多方式绑定提示 */}
              <p className="rounded-lg border border-[var(--color-line-soft)] bg-[var(--color-surface2)]/70 px-3 py-2 text-[11px] leading-relaxed text-[var(--color-ink-soft)]">
                支持手机、邮箱、Linux.do 绑定到同一账号；若目标方式曾单独登录过，验证后会自动合并数据。
              </p>

              {/* 手机号绑定 */}
              <section className="space-y-2 border-t border-[var(--color-line-soft)] pt-4">
                <div className="flex items-center justify-between">
                  <h3 className="text-xs font-semibold text-[var(--color-ink)]">手机号绑定</h3>
                  {profile?.has_phone && (
                    <span className="inline-flex items-center gap-1 text-[11px] text-[var(--color-down)]">
                      <CheckCircle size={13} weight="fill" />
                      已绑定 {profile.phone_masked}
                    </span>
                  )}
                </div>
                {providers?.sms ? (
                  <form onSubmit={submitBindPhone} className="space-y-2">
                    <div className="flex items-center gap-2">
                      <input
                        type="tel"
                        value={phoneInput}
                        onChange={(e) => setPhoneInput(e.target.value)}
                        placeholder={profile?.has_phone ? "输入新手机号换绑" : "输入 11 位手机号"}
                        className={inputCls}
                      />
                      <button
                        type="button"
                        onClick={sendBindPhoneOtp}
                        disabled={phoneCooldown > 0 || phoneBusy || !phoneInput.trim()}
                        className="h-9 shrink-0 rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 text-xs font-medium text-[var(--color-ink)] disabled:opacity-45"
                      >
                        {phoneCooldown > 0 ? `${phoneCooldown}s` : "发验证码"}
                      </button>
                    </div>
                    {phoneInput.trim().length >= 7 && (
                      <div className="flex items-center gap-2">
                        <input
                          type="text"
                          value={phoneCode}
                          onChange={(e) => setPhoneCode(e.target.value)}
                          maxLength={8}
                          placeholder="6 位短信验证码"
                          className={inputCls}
                        />
                        <button
                          type="submit"
                          disabled={phoneBusy || !phoneCode.trim()}
                          className="h-9 rounded-full bg-[var(--color-ink)] px-4 text-xs font-medium text-[var(--color-bg)] disabled:opacity-45"
                        >
                          确认绑定
                        </button>
                      </div>
                    )}
                  </form>
                ) : (
                  <p className="text-xs text-[var(--color-ink-faint)]">服务端暂未启用短信通道</p>
                )}
              </section>

              {/* 邮箱绑定 */}
              <section className="space-y-2 border-t border-[var(--color-line-soft)] pt-4">
                <div className="flex items-center justify-between">
                  <h3 className="text-xs font-semibold text-[var(--color-ink)]">邮箱绑定</h3>
                  {profile?.has_email && (
                    <span className="inline-flex items-center gap-1 text-[11px] text-[var(--color-down)]">
                      <CheckCircle size={13} weight="fill" />
                      已绑定 {profile.email_masked}
                    </span>
                  )}
                </div>
                {providers?.email ? (
                  <form onSubmit={submitBindEmail} className="space-y-2">
                    <div className="flex items-center gap-2">
                      <input
                        type="email"
                        value={emailInput}
                        onChange={(e) => setEmailInput(e.target.value)}
                        placeholder={
                          profile?.has_email
                            ? "输入新邮箱换绑"
                            : "输入邮箱（支持 163 / Gmail / QQ）"
                        }
                        className={inputCls}
                      />
                      <button
                        type="button"
                        onClick={sendBindEmailOtp}
                        disabled={emailCooldown > 0 || emailBusy || !emailInput.trim()}
                        className="h-9 shrink-0 rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 text-xs font-medium text-[var(--color-ink)] disabled:opacity-45"
                      >
                        {emailCooldown > 0 ? `${emailCooldown}s` : "发验证码"}
                      </button>
                    </div>
                    {emailInput.includes("@") && (
                      <div className="flex items-center gap-2">
                        <input
                          type="text"
                          value={emailCode}
                          onChange={(e) => setEmailCode(e.target.value)}
                          maxLength={8}
                          placeholder="6 位邮箱验证码"
                          className={inputCls}
                        />
                        <button
                          type="submit"
                          disabled={emailBusy || !emailCode.trim()}
                          className="h-9 rounded-full bg-[var(--color-ink)] px-4 text-xs font-medium text-[var(--color-bg)] disabled:opacity-45"
                        >
                          确认绑定
                        </button>
                      </div>
                    )}
                  </form>
                ) : (
                  <p className="text-xs text-[var(--color-ink-faint)]">
                    等待服务端配置 163 SMTP 授权码后即可绑定邮箱
                  </p>
                )}
              </section>

              {/* Linux.do 绑定状态 */}
              {providers?.linuxdo && (
                <section className="flex items-center justify-between border-t border-[var(--color-line-soft)] pt-4">
                  <div>
                    <h3 className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--color-ink)]">
                      <LinuxDoIcon size={16} />
                      <span>Linux.do 账号</span>
                    </h3>
                    <p className="text-[11px] text-[var(--color-ink-faint)]">
                      {profile?.has_linuxdo
                        ? profile.linuxdo_username
                          ? `已关联 @${profile.linuxdo_username}`
                          : "已关联 Linux.do 登录"
                        : "关联后可一键快捷登录"}
                    </p>
                  </div>
                  <a
                    href={`/api/auth/linuxdo/start?mode=bind&return_to=${encodeURIComponent(
                      window.location.pathname
                    )}&token=${encodeURIComponent(getToken() || "")}`}
                    className="inline-flex h-8 items-center rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] px-3.5 text-xs font-medium text-[var(--color-ink)] hover:border-[var(--color-ink)]"
                  >
                    {profile?.has_linuxdo ? "重新绑定" : "前往绑定"}
                  </a>
                </section>
              )}
            </div>

            <div className="flex items-center justify-between border-t border-[var(--color-line-soft)] bg-[var(--color-surface2)] px-5 py-3">
              <span className="text-[11px] text-[var(--color-ink-faint)]">
                聊天室与弹幕内容仅作盘中交流，不落盘历史记录
              </span>
              <button
                type="button"
                onClick={handleLogout}
                className="inline-flex h-8 items-center gap-1.5 rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] px-3.5 text-xs font-medium text-[var(--color-up)] hover:border-[var(--color-up)]"
              >
                <SignOut size={13} />
                <span>退出登录</span>
              </button>
            </div>
          </motion.div>
        </div>
      )}
    </AnimatePresence>
  );
}
