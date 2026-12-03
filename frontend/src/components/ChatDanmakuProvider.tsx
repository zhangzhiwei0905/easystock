/** 盘中实时聊天室与弹幕状态上下文（仅登录后连接并展示，无历史库与私聊）。 */
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import {
  api,
  ApiError,
  AUTH_CHANGE_EVENT,
  authApi,
  getToken,
  setDisplayName,
  setUsername,
  type UserProfile,
} from "../api/client";

export type DanmakuMode = "ribbon" | "float" | "off";
export type ChatStance = "neutral" | "bull" | "bear";

export interface ChatMessage {
  id: number;
  user_id: number;
  author: string;
  avatar_url: string;
  text: string;
  stance: ChatStance;
  as_danmaku: boolean;
  stocks: string[];
  time: string;
  ts: number;
}

type DanmakuListener = (msg: ChatMessage) => void;

interface ChatDanmakuContextValue {
  enabled: boolean;
  profile: UserProfile | null;
  refreshProfile: () => Promise<void>;
  onlineCount: number;
  selfUserId: number | null;
  messages: ChatMessage[];
  chatOpen: boolean;
  setChatOpen: (open: boolean) => void;
  docked: boolean;
  setDocked: (docked: boolean) => void;
  unreadCount: number;
  dmMode: DanmakuMode;
  setDmMode: (mode: DanmakuMode) => void;
  sendMessage: (text: string, stance: ChatStance, asDanmaku: boolean) => Promise<void>;
  subscribeDanmaku: (listener: DanmakuListener) => () => void;
  errorText: string;
  clearError: () => void;
  transport: "ws" | "poll";
}

const DM_MODE_KEY = "easystock_dm_mode";
const ChatDanmakuContext = createContext<ChatDanmakuContextValue | null>(null);

function loadStoredDmMode(): DanmakuMode {
  try {
    const val = localStorage.getItem(DM_MODE_KEY);
    if (val === "ribbon" || val === "float" || val === "off") return val;
  } catch {
    /* 忽略本地存储异常 */
  }
  return "ribbon";
}

export function ChatDanmakuProvider({ children }: { children: ReactNode }) {
  const [token, setTokenState] = useState<string | null>(() => getToken());
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [onlineCount, setOnlineCount] = useState(0);
  const [selfUserId, setSelfUserId] = useState<number | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [chatOpen, setChatOpenState] = useState(false);
  const [docked, setDocked] = useState(false);
  const [unreadCount, setUnreadCount] = useState(0);
  const [dmMode, setDmModeState] = useState<DanmakuMode>(loadStoredDmMode);
  const [errorText, setErrorText] = useState("");
  const [transport, setTransport] = useState<"ws" | "poll">("ws");

  const listenersRef = useRef(new Set<DanmakuListener>());
  const wsRef = useRef<WebSocket | null>(null);
  const chatOpenRef = useRef(chatOpen);
  chatOpenRef.current = chatOpen;
  const selfUserIdRef = useRef(selfUserId);
  selfUserIdRef.current = selfUserId;
  const hasMessagesRef = useRef(false);
  hasMessagesRef.current = messages.length > 0;
  const seenMsgIdsRef = useRef<Set<number>>(new Set());
  const lastMsgIdRef = useRef(0);
  const pollTimerRef = useRef<number | null>(null);
  const retryTimerRef = useRef<number | null>(null);
  const pingTimerRef = useRef<number | null>(null);

  const enabled = Boolean(token);

  // 同步鉴权变更（登录 / 退出 / 多标签页切换）
  useEffect(() => {
    const syncAuth = () => setTokenState(getToken());
    window.addEventListener(AUTH_CHANGE_EVENT, syncAuth);
    window.addEventListener("storage", syncAuth);
    return () => {
      window.removeEventListener(AUTH_CHANGE_EVENT, syncAuth);
      window.removeEventListener("storage", syncAuth);
    };
  }, []);

  // 根据是否登录以及是否显示顶部弹幕条，同步页面粘性偏移 CSS 变量
  useEffect(() => {
    const offset = enabled && dmMode === "ribbon" ? "7.75rem" : "5rem";
    document.documentElement.style.setProperty("--sticky-top-offset", offset);
  }, [enabled, dmMode]);

  const setDmMode = useCallback((mode: DanmakuMode) => {
    setDmModeState(mode);
    try {
      localStorage.setItem(DM_MODE_KEY, mode);
    } catch {
      /* 忽略 */
    }
  }, []);

  const setChatOpen = useCallback((open: boolean) => {
    setChatOpenState(open);
    if (open) {
      setUnreadCount(0);
    } else {
      setDocked(false);
    }
  }, []);

  const emitDanmaku = useCallback((msg: ChatMessage) => {
    if (!msg.as_danmaku) return;
    listenersRef.current.forEach((fn) => fn(msg));
  }, []);

  const appendMessages = useCallback(
    (incoming: ChatMessage[], triggerDanmaku: boolean) => {
      if (!incoming.length) return;
      const fresh = incoming.filter((m) => !seenMsgIdsRef.current.has(m.id));
      if (!fresh.length) return;
      fresh.forEach((m) => seenMsgIdsRef.current.add(m.id));
      lastMsgIdRef.current = Math.max(
        lastMsgIdRef.current,
        ...fresh.map((m) => m.id)
      );
      setMessages((prev) => [...prev, ...fresh].slice(-40));
      if (!chatOpenRef.current) {
        const curUid = selfUserIdRef.current;
        const unreadDelta = fresh.filter((m) => m.user_id !== curUid).length;
        if (unreadDelta > 0) setUnreadCount((c) => c + unreadDelta);
      }
      if (triggerDanmaku) {
        fresh.forEach((m) => emitDanmaku(m));
      }
    },
    [emitDanmaku]
  );

  const refreshProfile = useCallback(async () => {
    if (!getToken()) {
      setProfile(null);
      return;
    }
    try {
      const p = await authApi.me();
      setProfile(p);
      setUsername(p.username);
      if (p.display_name) setDisplayName(p.display_name);
    } catch {
      /* 401 时由 client.ts 清理 token */
    }
  }, []);

  useEffect(() => {
    if (!token) {
      setProfile(null);
      setMessages([]);
      setOnlineCount(0);
      setSelfUserId(null);
      setChatOpenState(false);
      setDocked(false);
      seenMsgIdsRef.current.clear();
      lastMsgIdRef.current = 0;
      return;
    }
    void refreshProfile();
  }, [token, refreshProfile]);

  useEffect(() => {
    if (!token) return;
    let disposed = false;

    const clearTimers = () => {
      if (pollTimerRef.current) {
        window.clearInterval(pollTimerRef.current);
        pollTimerRef.current = null;
      }
      if (retryTimerRef.current) {
        window.clearTimeout(retryTimerRef.current);
        retryTimerRef.current = null;
      }
      if (pingTimerRef.current) {
        window.clearInterval(pingTimerRef.current);
        pingTimerRef.current = null;
      }
    };

    const runPoll = async (isInitial: boolean) => {
      if (disposed || !getToken()) return;
      try {
        const res = await api.get<{
          online_count: number;
          self_user_id: number;
          messages: ChatMessage[];
          latest_id: number;
        }>(`/api/chat/poll?since_id=${isInitial ? 0 : lastMsgIdRef.current}`);
        if (disposed) return;
        setOnlineCount(res.online_count);
        setSelfUserId(res.self_user_id);
        if (isInitial) {
          lastMsgIdRef.current = res.latest_id;
          setMessages(res.messages);
          res.messages.slice(-2).forEach((m) => emitDanmaku(m));
        } else {
          appendMessages(res.messages, true);
        }
      } catch {
        /* 网络抖动静默等待下一次轮询 */
      }
    };

    const startPolling = () => {
      if (pollTimerRef.current) return;
      setTransport("poll");
      void runPoll(lastMsgIdRef.current === 0 && !hasMessagesRef.current);
      pollTimerRef.current = window.setInterval(() => {
        if (document.visibilityState === "visible") void runPoll(false);
      }, 2600);
    };

    const connectWs = () => {
      if (disposed || !getToken()) return;
      const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
      const url = `${proto}//${window.location.host}/api/ws/chat?token=${encodeURIComponent(token)}`;
      let opened = false;
      const ws = new WebSocket(url);
      wsRef.current = ws;

      ws.onopen = () => {
        if (disposed) {
          ws.close();
          return;
        }
        opened = true;
        setTransport("ws");
        if (pollTimerRef.current) {
          window.clearInterval(pollTimerRef.current);
          pollTimerRef.current = null;
        }
        pingTimerRef.current = window.setInterval(() => {
          if (ws.readyState === WebSocket.OPEN) {
            ws.send('{"type":"ping"}');
          }
        }, 25_000);
      };

      ws.onmessage = (event) => {
        try {
          const data = JSON.parse(event.data);
          if (data.type === "init") {
            setOnlineCount(Number(data.online_count || 1));
            setSelfUserId(Number(data.self_user_id || 0));
            const list: ChatMessage[] = Array.isArray(data.messages) ? data.messages : [];
            setMessages(list);
            if (list.length > 0) {
              lastMsgIdRef.current = Math.max(...list.map((m) => m.id));
              list.slice(-2).forEach((m) => emitDanmaku(m));
            }
          } else if (data.type === "presence") {
            setOnlineCount(Number(data.online_count || 1));
          } else if (data.type === "msg" && data.message) {
            appendMessages([data.message as ChatMessage], true);
          } else if (data.type === "error" && data.detail) {
            setErrorText(String(data.detail));
          }
        } catch {
          /* 忽略无法解析的消息 */
        }
      };

      ws.onclose = (ev) => {
        if (pingTimerRef.current) {
          window.clearInterval(pingTimerRef.current);
          pingTimerRef.current = null;
        }
        wsRef.current = null;
        if (disposed || ev.code === 4401 || !getToken()) return;
        startPolling();
        if (opened) {
          retryTimerRef.current = window.setTimeout(connectWs, 12_000);
        }
      };

      ws.onerror = () => {
        if (!opened) startPolling();
      };
    };

    connectWs();

    return () => {
      disposed = true;
      clearTimers();
      if (wsRef.current) {
        wsRef.current.close();
        wsRef.current = null;
      }
    };
  }, [token, appendMessages, emitDanmaku]);

  const sendMessage = useCallback(
    async (rawText: string, stance: ChatStance, asDanmaku: boolean) => {
      const clean = rawText.trim();
      if (!clean) return;
      setErrorText("");

      const ws = wsRef.current;
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(
          JSON.stringify({
            type: "send",
            text: clean,
            stance,
            as_danmaku: asDanmaku,
          })
        );
        return;
      }

      try {
        const res = await api.post<{
          ok: boolean;
          message: ChatMessage;
          online_count: number;
        }>("/api/chat/send", {
          text: clean,
          stance,
          as_danmaku: asDanmaku,
        });
        setOnlineCount(res.online_count);
        appendMessages([res.message], true);
      } catch (err) {
        const msg = err instanceof ApiError ? err.message : "发送失败，请重试";
        setErrorText(msg);
        throw err;
      }
    },
    [appendMessages]
  );

  const subscribeDanmaku = useCallback((listener: DanmakuListener) => {
    listenersRef.current.add(listener);
    return () => {
      listenersRef.current.delete(listener);
    };
  }, []);

  const clearError = useCallback(() => setErrorText(""), []);

  const value = useMemo<ChatDanmakuContextValue>(
    () => ({
      enabled,
      profile,
      refreshProfile,
      onlineCount,
      selfUserId,
      messages,
      chatOpen,
      setChatOpen,
      docked,
      setDocked,
      unreadCount,
      dmMode,
      setDmMode,
      sendMessage,
      subscribeDanmaku,
      errorText,
      clearError,
      transport,
    }),
    [
      enabled,
      profile,
      refreshProfile,
      onlineCount,
      selfUserId,
      messages,
      chatOpen,
      setChatOpen,
      docked,
      unreadCount,
      dmMode,
      setDmMode,
      sendMessage,
      subscribeDanmaku,
      errorText,
      clearError,
      transport,
    ]
  );

  return (
    <ChatDanmakuContext.Provider value={value}>{children}</ChatDanmakuContext.Provider>
  );
}

export function useChatDanmaku() {
  const ctx = useContext(ChatDanmakuContext);
  if (!ctx) {
    throw new Error("useChatDanmaku must be used within ChatDanmakuProvider");
  }
  return ctx;
}
