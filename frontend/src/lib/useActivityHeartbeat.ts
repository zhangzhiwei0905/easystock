import { useEffect, useRef } from "react";
import { api, AUTH_CHANGE_EVENT, getToken } from "../api/client";

const HEARTBEAT_INTERVAL_MS = 60_000;
const IDLE_CUTOFF_MS = 180_000;

/** 仅在用户已登录、页面前台可见且近 3 分钟内有真实操作时上报 60 秒活跃心跳。 */
export function useActivityHeartbeat(pathname: string) {
  const pathRef = useRef(pathname);
  const lastInteractRef = useRef(Date.now());
  pathRef.current = pathname;

  useEffect(() => {
    lastInteractRef.current = Date.now();
  }, [pathname]);

  useEffect(() => {
    function markActive() {
      lastInteractRef.current = Date.now();
    }

    const events = ["pointerdown", "keydown", "scroll", "touchstart"] as const;
    events.forEach((ev) => window.addEventListener(ev, markActive, { passive: true }));

    function sendHeartbeat() {
      if (!getToken()) return;
      if (document.visibilityState !== "visible") return;
      if (Date.now() - lastInteractRef.current > IDLE_CUTOFF_MS) return;
      api.post("/api/auth/heartbeat", { path: pathRef.current, seconds: 60 }).catch(() => {
        /* 统计心跳静默失败，不影响主站使用 */
      });
    }

    function onVisibilityOrAuth() {
      if (document.visibilityState === "visible") {
        markActive();
        sendHeartbeat();
      }
    }

    // 登录后先记录一次进入心跳
    sendHeartbeat();
    const timer = window.setInterval(sendHeartbeat, HEARTBEAT_INTERVAL_MS);
    document.addEventListener("visibilitychange", onVisibilityOrAuth);
    window.addEventListener(AUTH_CHANGE_EVENT, onVisibilityOrAuth);

    return () => {
      window.clearInterval(timer);
      events.forEach((ev) => window.removeEventListener(ev, markActive));
      document.removeEventListener("visibilitychange", onVisibilityOrAuth);
      window.removeEventListener(AUTH_CHANGE_EVENT, onVisibilityOrAuth);
    };
  }, []);
}
