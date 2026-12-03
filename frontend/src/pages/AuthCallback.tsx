/** OAuth2 登录/绑定回调落地页：消费一次性 ticket 换取正式会话 token。 */
import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import {
  ACCOUNT_MERGED_EVENT,
  ApiError,
  authApi,
  setDisplayName,
  setToken,
  setUsername,
} from "../api/client";
import { Card } from "../components/ui";
import { showToast } from "../lib/toast";
import { clearFetchCache } from "../lib/useFetch";

export default function AuthCallback() {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const [error, setError] = useState("");

  useEffect(() => {
    const oauthErr = searchParams.get("error");
    if (oauthErr) {
      setError(oauthErr);
      return;
    }
    const ticket = searchParams.get("ticket") || "";
    const returnTo = searchParams.get("return_to") || "/portfolio";
    const bound = searchParams.get("bound") || "";
    const merged = searchParams.get("merged") === "1";
    if (!ticket) {
      setError("缺少授权凭据，请重新登录");
      return;
    }

    let cancelled = false;
    authApi
      .oauthExchange(ticket)
      .then((res) => {
        if (cancelled) return;
        clearFetchCache();
        setToken(res.token);
        setUsername(res.username);
        if (res.display_name) setDisplayName(res.display_name);
        if (bound === "linuxdo") {
          if (merged) window.dispatchEvent(new Event(ACCOUNT_MERGED_EVENT));
          showToast(
            merged
              ? "Linux.do 绑定成功，已自动合并原账号为同一账号"
              : "Linux.do 绑定成功，后续可直接一键登录",
            "success"
          );
        } else {
          showToast(`登录成功，欢迎回来 ${res.display_name || res.username}`, "success");
        }
        navigate(returnTo.startsWith("/") ? returnTo : "/portfolio", { replace: true });
      })
      .catch((e) => {
        if (cancelled) return;
        setError(e instanceof ApiError ? e.message : "第三方登录失败");
      });

    return () => {
      cancelled = true;
    };
  }, [searchParams, navigate]);

  return (
    <div className="grid min-h-dvh place-items-center bg-[var(--color-bg)] px-4">
      <Card className="w-full max-w-sm space-y-4 p-6 text-center">
        <h1 className="text-base font-semibold text-[var(--color-ink)]">
          {error ? "登录未能完成" : "正在完成账号登录…"}
        </h1>
        {error ? (
          <>
            <p className="text-xs leading-5 text-[var(--color-up)]">{error}</p>
            <Link
              to="/portfolio"
              className="inline-flex h-10 items-center justify-center rounded-full bg-[var(--color-ink)] px-5 text-xs font-medium text-[var(--color-bg)]"
            >
              返回登录页
            </Link>
          </>
        ) : (
          <p className="text-xs text-[var(--color-ink-faint)]">正在验证授权凭据，请稍候</p>
        )}
      </Card>
    </div>
  );
}
