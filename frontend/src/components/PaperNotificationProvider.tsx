import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api, AUTH_CHANGE_EVENT, getToken } from "../api/client";
import {
  PaperNotificationContext,
  type PaperNotificationsResp,
  type PaperTradeItem,
} from "../lib/paperNotifications";
import { isTradingHours } from "../lib/trading";

const POLL_MS = 15_000;
const TRADING_CHECK_MS = 30_000;

interface NotificationSnapshot {
  date: string;
  lastSeenTradeId: number;
  latestTradeId: number;
  unreadCount: number;
  unreadTrades: PaperTradeItem[];
  todayCount: number;
  todayTrades: PaperTradeItem[];
}

const EMPTY_SNAPSHOT: NotificationSnapshot = {
  date: "",
  lastSeenTradeId: 0,
  latestTradeId: 0,
  unreadCount: 0,
  unreadTrades: [],
  todayCount: 0,
  todayTrades: [],
};

function toSnapshot(resp: PaperNotificationsResp): NotificationSnapshot {
  return {
    date: resp.date ?? "",
    lastSeenTradeId: Number(resp.last_seen_trade_id ?? 0),
    latestTradeId: Number(resp.latest_trade_id ?? 0),
    unreadCount: Number(resp.unread_count ?? 0),
    unreadTrades: Array.isArray(resp.unread_trades) ? resp.unread_trades : [],
    todayCount: Number(resp.today_count ?? 0),
    todayTrades: Array.isArray(resp.today_trades) ? resp.today_trades : [],
  };
}

/** 全局模拟操盘成交提醒状态源：盘中 15 秒轻量轮询，未登录不发请求。 */
export function PaperNotificationProvider({ children }: { children: ReactNode }) {
  const [authed, setAuthed] = useState(() => Boolean(getToken()));
  const [trading, setTrading] = useState(isTradingHours);
  const [snapshot, setSnapshot] = useState<NotificationSnapshot>(EMPTY_SNAPSHOT);
  const [acking, setAcking] = useState(false);
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    const syncAuth = () => {
      const next = Boolean(getToken());
      setAuthed(next);
      if (!next) {
        setSnapshot(EMPTY_SNAPSHOT);
      }
    };
    window.addEventListener(AUTH_CHANGE_EVENT, syncAuth);
    window.addEventListener("storage", syncAuth);
    return () => {
      window.removeEventListener(AUTH_CHANGE_EVENT, syncAuth);
      window.removeEventListener("storage", syncAuth);
    };
  }, []);

  useEffect(() => {
    const tick = window.setInterval(() => setTrading(isTradingHours()), TRADING_CHECK_MS);
    return () => window.clearInterval(tick);
  }, []);

  const refresh = useCallback(async () => {
    if (!getToken()) {
      setSnapshot(EMPTY_SNAPSHOT);
      return;
    }
    try {
      const resp = await api.get<PaperNotificationsResp>("/api/paper/notifications");
      setSnapshot(toSnapshot(resp));
    } catch {
      /* 瞬时失败保留上一份提醒状态，不打断用户当前页面阅读 */
    }
  }, []);

  useEffect(() => {
    if (!authed) {
      setSnapshot(EMPTY_SNAPSHOT);
      return;
    }
    void refresh();
    if (trading) {
      timerRef.current = window.setInterval(() => {
        if (document.visibilityState === "visible") {
          void refresh();
        }
      }, POLL_MS);
    }
    const onVisible = () => {
      if (document.visibilityState === "visible") {
        void refresh();
      }
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      if (timerRef.current) {
        window.clearInterval(timerRef.current);
        timerRef.current = null;
      }
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [authed, trading, refresh]);

  const ack = useCallback(async (upToId?: number) => {
    if (!getToken()) return;
    setAcking(true);
    try {
      const body = upToId != null ? { up_to_id: upToId } : {};
      const resp = await api.post<PaperNotificationsResp>("/api/paper/notifications/ack", body);
      setSnapshot(toSnapshot(resp));
    } catch {
      /* 确认失败时保留未读状态，下次操作可重试 */
    } finally {
      setAcking(false);
    }
  }, []);

  const value = useMemo(
    () => ({
      authed,
      ...snapshot,
      acking,
      refresh,
      ack,
    }),
    [authed, snapshot, acking, refresh, ack],
  );

  return (
    <PaperNotificationContext.Provider value={value}>
      {children}
    </PaperNotificationContext.Provider>
  );
}
