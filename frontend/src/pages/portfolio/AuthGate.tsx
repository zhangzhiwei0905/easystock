import { useEffect, useMemo, useState } from "react";
import { LockKey } from "@phosphor-icons/react";
import LinuxDoIcon from "../../components/LinuxDoIcon";
import { showToast } from "../../lib/toast";
import {
  ApiError,
  authApi,
  setDisplayName,
  setToken,
  setUsername,
  type AuthProviders,
  type AuthResp,
} from "../../api/client";
import { Card } from "../../components/ui";

type AuthChannel = "sms" | "email";

export default function AuthGate({
  onAuthed,
  title = "登录 EasyStock",
  subtitle = "登录后可同步个人持仓，并解锁盘中聊天室与实时弹幕",
}: {
  onAuthed: () => void;
  title?: string;
  subtitle?: string;
}) {
  const [providers, setProviders] = useState<AuthProviders>({
    password: false,
    sms: false,
    email: false,
    linuxdo: false,
    registration_enabled: true,
  });
  const [providersLoaded, setProvidersLoaded] = useState(false);
  const [channel, setChannel] = useState<AuthChannel>("sms");

  // 手机短信
  const [phone, setPhone] = useState("");
  const [smsCode, setSmsCode] = useState("");
  const [smsCooldown, setSmsCooldown] = useState(0);
  const [smsRegistered, setSmsRegistered] = useState<boolean | null>(null);

  // 邮箱验证码
  const [email, setEmail] = useState("");
  const [emailCode, setEmailCode] = useState("");
  const [emailCooldown, setEmailCooldown] = useState(0);
  const [emailRegistered, setEmailRegistered] = useState<boolean | null>(null);

  const [err, setErr] = useState("");
  const [hint, setHint] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    authApi
      .providers()
      .then((p) => {
        if (cancelled) return;
        setProviders(p);
        setProvidersLoaded(true);
        if (p.sms) setChannel("sms");
        else if (p.email) setChannel("email");
      })
      .catch(() => {
        if (!cancelled) setProvidersLoaded(true);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (smsCooldown <= 0 && emailCooldown <= 0) return;
    const t = window.setInterval(() => {
      setSmsCooldown((v) => (v > 0 ? v - 1 : 0));
      setEmailCooldown((v) => (v > 0 ? v - 1 : 0));
    }, 1000);
    return () => window.clearInterval(t);
  }, [smsCooldown, emailCooldown]);

  const availableTabs = useMemo(() => {
    const list: { key: AuthChannel; label: string }[] = [];
    if (providers.sms) list.push({ key: "sms", label: "手机验证码" });
    if (providers.email) list.push({ key: "email", label: "邮箱验证码" });
    return list;
  }, [providers]);

  function finishAuth(r: AuthResp) {
    setToken(r.token);
    setUsername(r.username);
    if (r.display_name) setDisplayName(r.display_name);
    showToast(
      r.is_new_user
        ? `注册并登录成功，欢迎 ${r.display_name || r.username}`
        : `登录成功，欢迎回来 ${r.display_name || r.username}`,
      "success"
    );
    onAuthed();
  }

  async function sendSmsOtp() {
    if (!phone.trim() || smsCooldown > 0 || busy) return;
    setBusy(true);
    setErr("");
    setHint("");
    try {
      const r = await authApi.smsSend(phone.trim(), "login");
      setSmsRegistered(r.registered);
      setSmsCooldown(60);
      setHint(
        r.dev_code
          ? `开发联调验证码：${r.dev_code}`
          : r.registered
            ? "验证码已发送到你的手机，请注意查收"
            : "新手机号验证通过后将自动为你创建账号"
      );
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "验证码发送失败");
    } finally {
      setBusy(false);
    }
  }

  async function sendEmailOtp() {
    if (!email.trim() || emailCooldown > 0 || busy) return;
    setBusy(true);
    setErr("");
    setHint("");
    try {
      const r = await authApi.emailSend(email.trim(), "login");
      setEmailRegistered(r.registered);
      setEmailCooldown(60);
      setHint(
        r.dev_code
          ? `开发联调验证码：${r.dev_code}`
          : r.registered
            ? "验证码已发送至你的邮箱，请注意查收（若未收到请查看垃圾箱）"
            : "新邮箱验证通过后将自动为你创建账号"
      );
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "邮件发送失败");
    } finally {
      setBusy(false);
    }
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr("");
    try {
      if (channel === "sms") {
        finishAuth(await authApi.smsLogin(phone.trim(), smsCode.trim()));
      } else {
        finishAuth(await authApi.emailLogin(email.trim(), emailCode.trim()));
      }
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "操作失败");
    } finally {
      setBusy(false);
    }
  }

  const inputCls =
    "min-h-11 w-full rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] px-3.5 py-2 text-base text-[var(--color-ink)] outline-none transition-colors placeholder:text-[var(--color-ink-faint)] focus:border-[var(--color-accent)] md:text-sm";

  return (
    <div className="grid min-h-[60vh] place-items-center px-4">
      <Card className="w-full max-w-md p-6 sm:p-7">
        <div className="mb-5 flex flex-col items-center text-center">
          <div className="mb-3 grid h-11 w-11 place-items-center rounded-lg bg-[var(--color-accent-soft)] text-[var(--color-accent-strong)]">
            <LockKey size={21} weight="bold" />
          </div>
          <h1 className="text-lg font-semibold text-[var(--color-ink)]">{title}</h1>
          <p className="mt-1 text-xs leading-5 text-[var(--color-ink-faint)]">{subtitle}</p>
        </div>

        {/* 通道切换胶囊 */}
        {availableTabs.length > 1 && (
          <div
            className="mb-4 grid gap-1 rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] p-1"
            style={{ gridTemplateColumns: `repeat(${availableTabs.length}, minmax(0, 1fr))` }}
          >
            {availableTabs.map((t) => (
              <button
                key={t.key}
                type="button"
                onClick={() => {
                  setChannel(t.key);
                  setErr("");
                  setHint("");
                }}
                aria-pressed={channel === t.key}
                className={`min-h-9 rounded-full px-2 text-xs font-medium whitespace-nowrap transition-colors ${
                  channel === t.key
                    ? "bg-[var(--color-ink)] text-[var(--color-bg)]"
                    : "text-[var(--color-ink-soft)] hover:text-[var(--color-ink)]"
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>
        )}

        {(!providersLoaded || availableTabs.length > 0) && (
          <form onSubmit={submit} className="space-y-3">
          {channel === "sms" && (
            <>
              <div>
                <label htmlFor="auth-phone" className="mb-1.5 block text-xs font-medium text-[var(--color-ink-soft)]">
                  手机号码
                </label>
                <div className="flex items-center gap-2">
                  <input
                    id="auth-phone"
                    type="tel"
                    value={phone}
                    onChange={(e) => setPhone(e.target.value)}
                    placeholder="11 位中国大陆手机号"
                    autoComplete="tel"
                    autoFocus
                    required
                    className={inputCls}
                  />
                  <button
                    type="button"
                    onClick={sendSmsOtp}
                    disabled={smsCooldown > 0 || busy || !phone.trim()}
                    className="h-11 shrink-0 rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] px-4 text-xs font-medium text-[var(--color-ink)] transition-colors hover:border-[var(--color-ink)] disabled:opacity-45"
                  >
                    {smsCooldown > 0 ? `${smsCooldown}s 后重发` : "获取验证码"}
                  </button>
                </div>
              </div>
              <div>
                <label htmlFor="auth-sms-code" className="mb-1.5 block text-xs font-medium text-[var(--color-ink-soft)]">
                  短信验证码
                </label>
                <input
                  id="auth-sms-code"
                  type="text"
                  inputMode="numeric"
                  value={smsCode}
                  onChange={(e) => setSmsCode(e.target.value)}
                  placeholder="6 位数字验证码"
                  maxLength={8}
                  required
                  className={inputCls}
                />
              </div>
            </>
          )}

          {channel === "email" && (
            <>
              <div>
                <label htmlFor="auth-email" className="mb-1.5 block text-xs font-medium text-[var(--color-ink-soft)]">
                  邮箱地址
                </label>
                <div className="flex items-center gap-2">
                  <input
                    id="auth-email"
                    type="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="支持 163 / Gmail / QQ 等邮箱"
                    autoComplete="email"
                    autoFocus
                    required
                    className={inputCls}
                  />
                  <button
                    type="button"
                    onClick={sendEmailOtp}
                    disabled={emailCooldown > 0 || busy || !email.trim()}
                    className="h-11 shrink-0 rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] px-4 text-xs font-medium text-[var(--color-ink)] transition-colors hover:border-[var(--color-ink)] disabled:opacity-45"
                  >
                    {emailCooldown > 0 ? `${emailCooldown}s 后重发` : "获取验证码"}
                  </button>
                </div>
              </div>
              <div>
                <label htmlFor="auth-email-code" className="mb-1.5 block text-xs font-medium text-[var(--color-ink-soft)]">
                  邮箱验证码
                </label>
                <input
                  id="auth-email-code"
                  type="text"
                  inputMode="numeric"
                  value={emailCode}
                  onChange={(e) => setEmailCode(e.target.value)}
                  placeholder="6 位数字验证码"
                  maxLength={8}
                  required
                  className={inputCls}
                />
              </div>
            </>
          )}

          {hint && <p className="text-xs text-[var(--color-down)]">{hint}</p>}
          {err && (
            <p role="alert" className="text-xs text-[var(--color-up)]">
              {err}
            </p>
          )}

          <button
            type="submit"
            disabled={busy}
            className="min-h-11 w-full rounded-full bg-[var(--color-accent)] px-6 py-2.5 text-sm font-semibold text-[#fcfcfd] transition-colors hover:bg-[var(--color-accent-strong)] disabled:opacity-50"
          >
            {busy
              ? "提交中…"
              : channel === "sms"
                ? smsRegistered === false
                  ? "验证并自动注册"
                  : "手机验证码登录"
                : emailRegistered === false
                  ? "验证并自动注册"
                  : "邮箱验证码登录"}
          </button>
        </form>
        )}

        {providers.linuxdo && (
          <div className="mt-4 space-y-3 border-t border-[var(--color-line-soft)] pt-4">
            <a
              href={`/api/auth/linuxdo/start?mode=login&return_to=${encodeURIComponent(
                window.location.pathname || "/portfolio"
              )}`}
              className="flex min-h-10 w-full items-center justify-center gap-2 rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] px-4 text-xs font-medium text-[var(--color-ink)] transition-colors hover:border-[var(--color-ink)]"
            >
              <LinuxDoIcon size={18} />
              <span>使用 Linux.do 账号一键登录</span>
            </a>
          </div>
        )}
      </Card>
    </div>
  );
}
