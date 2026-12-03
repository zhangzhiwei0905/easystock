/** 全局盘中实时聊天室浮窗（仅登录后可用，支持浮窗/右侧停靠、观点标签、同步弹幕与个股跳转）。 */
import { useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  ArrowsOutLineHorizontal,
  ChatCircleText,
  PaperPlaneRight,
  X,
} from "@phosphor-icons/react";
import { useChatDanmaku, type ChatStance } from "./ChatDanmakuProvider";
import { useStockDrawer } from "./StockDrawerProvider";

const STOCK_TOKEN_RE = /(\$?(?:60|00|30|68|8[0-9]|51|56|58|15|16)\d{4})/g;

function ChatTextWithStocks({
  text,
  onPickStock,
}: {
  text: string;
  onPickStock: (code: string) => void;
}) {
  const parts = text.split(STOCK_TOKEN_RE);
  return (
    <>
      {parts.map((part, idx) => {
        if (/^\$?\d{6}$/.test(part)) {
          const code = part.replace(/^\$/, "");
          return (
            <button
              key={`${code}-${idx}`}
              type="button"
              onClick={() => onPickStock(code)}
              className="mx-0.5 inline-flex items-center rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] px-2 py-0.2 font-mono text-[11px] font-medium text-[var(--color-ink)] transition-colors hover:border-[var(--color-ink)]"
            >
              {code}
            </button>
          );
        }
        return <span key={idx}>{part}</span>;
      })}
    </>
  );
}

export default function ChatRoomPanel() {
  const {
    enabled,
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
    errorText,
    clearError,
  } = useChatDanmaku();
  const { open: openStockDrawer } = useStockDrawer();

  const [input, setInput] = useState("");
  const [stance, setStance] = useState<ChatStance>("neutral");
  const [syncDanmaku, setSyncDanmaku] = useState(true);
  const [sending, setSending] = useState(false);

  const listRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!chatOpen) return;
    const el = listRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [chatOpen, messages.length]);

  useEffect(() => {
    if (!chatOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setChatOpen(false);
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [chatOpen, setChatOpen]);

  if (!enabled) return null;

  const maxLen = syncDanmaku ? 45 : 120;

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    const clean = input.trim();
    if (!clean || sending) return;
    setSending(true);
    clearError();
    try {
      await sendMessage(clean, stance, syncDanmaku);
      setInput("");
      if (syncDanmaku && dmMode === "off") {
        setDmMode("ribbon");
      }
    } catch {
      /* 错误提示由 context errorText 展示 */
    } finally {
      setSending(false);
    }
  }

  return (
    <>
      {/* 右下角收起态入口胶囊 */}
      <AnimatePresence>
        {!chatOpen && (
          <motion.button
            type="button"
            initial={{ opacity: 0, y: 12, scale: 0.96 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 12, scale: 0.96 }}
            transition={{ duration: 0.16 }}
            onClick={() => setChatOpen(true)}
            aria-label="打开盘中聊天室"
            className="fixed right-4 bottom-[max(1.25rem,env(safe-area-inset-bottom))] z-45 inline-flex h-11 items-center gap-2 rounded-full bg-[var(--color-ink)] px-4 text-xs font-semibold text-[var(--color-bg)] shadow-[var(--shadow-popover)] transition-transform hover:-translate-y-0.5 active:scale-[0.98] sm:right-5 sm:bottom-5"
          >
            <span className="h-2 w-2 animate-pulse rounded-full bg-[var(--color-down)]" />
            <ChatCircleText size={16} weight="bold" />
            <span>盘中聊天室</span>
            <span className="tnum opacity-80">{onlineCount || 1}</span>
            {unreadCount > 0 && (
              <span className="tnum rounded-full bg-[var(--color-accent)] px-1.5 py-0.5 text-[10px] leading-none text-white">
                {unreadCount > 99 ? "99+" : unreadCount}
              </span>
            )}
          </motion.button>
        )}
      </AnimatePresence>

      {/* 展开态聊天室面板 */}
      <AnimatePresence>
        {chatOpen && (
          <motion.section
            role="dialog"
            aria-label="盘中实时聊天室"
            initial={{ opacity: 0, y: 16, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 16, scale: 0.98 }}
            transition={{ duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
            className={
              docked
                ? "fixed inset-x-0 bottom-0 z-46 flex h-[76dvh] flex-col overflow-hidden rounded-t-2xl border border-[var(--color-line)] bg-[var(--color-surface)] shadow-[var(--shadow-popover)] sm:inset-x-auto sm:top-[6.5rem] sm:right-0 sm:bottom-0 sm:h-[calc(100dvh-6.5rem)] sm:w-[396px] sm:rounded-none sm:border-t-0 sm:border-r-0 sm:border-b-0 sm:shadow-none"
                : "fixed inset-x-0 bottom-0 z-46 flex h-[76dvh] flex-col overflow-hidden rounded-t-2xl border border-[var(--color-line)] bg-[var(--color-surface)] shadow-[var(--shadow-popover)] sm:inset-x-auto sm:right-5 sm:bottom-5 sm:h-[min(560px,calc(100dvh-7rem))] sm:w-[384px] sm:rounded-xl"
            }
          >
            {/* 头部 */}
            <div className="flex items-center justify-between gap-2 border-b border-[var(--color-line-soft)] bg-[var(--color-surface2)] px-3.5 py-2.5">
              <div className="flex min-w-0 items-center gap-2">
                <span className="h-2 w-2 shrink-0 animate-pulse rounded-full bg-[var(--color-down)]" />
                <span className="text-sm font-semibold text-[var(--color-ink)]">盘中聊天室</span>
                <span className="rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] px-2 py-0.5 text-[10px] text-[var(--color-ink-faint)]">
                  仅实时 · 不存历史
                </span>
              </div>
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  onClick={() => setDocked(!docked)}
                  aria-label={docked ? "切换为悬浮窗口" : "停靠到右侧"}
                  title={docked ? "切换为悬浮窗口" : "停靠到右侧"}
                  className="hidden h-7 w-7 place-items-center rounded-full text-[var(--color-ink-soft)] transition-colors hover:bg-[var(--color-surface3)] hover:text-[var(--color-ink)] sm:grid"
                >
                  <ArrowsOutLineHorizontal size={15} />
                </button>
                <button
                  type="button"
                  onClick={() => setChatOpen(false)}
                  aria-label="收起聊天室"
                  className="grid h-7 w-7 place-items-center rounded-full text-[var(--color-ink-soft)] transition-colors hover:bg-[var(--color-surface3)] hover:text-[var(--color-ink)]"
                >
                  <X size={15} />
                </button>
              </div>
            </div>

            {/* 状态条 */}
            <div className="flex items-center justify-between border-b border-[var(--color-line-soft)] px-3.5 py-1.5 text-[11px] text-[var(--color-ink-faint)]">
              <span>
                <strong className="tnum text-[var(--color-ink-soft)]">{onlineCount || 1}</strong> 位股友在线 · 点击代码查看个股详情
              </span>
            </div>

            {/* 消息流 */}
            <div ref={listRef} className="flex-1 space-y-2.5 overflow-y-auto px-3.5 py-3">
              {messages.length === 0 ? (
                <div className="grid h-full place-items-center px-4 text-center text-xs leading-6 text-[var(--color-ink-faint)]">
                  暂无实时消息，发一句聊聊当前盘面或个股吧（支持直接输入 6 位代码如 000530）
                </div>
              ) : (
                messages.map((m) => {
                  const isMine = Boolean(selfUserId && m.user_id === selfUserId);
                  return (
                    <div key={m.id} className="flex flex-col gap-1">
                      <div className="flex items-center gap-1.5 text-[11px] text-[var(--color-ink-faint)]">
                        <span
                          className={
                            isMine
                              ? "font-semibold text-[var(--color-ink)]"
                              : "font-medium text-[var(--color-ink-soft)]"
                          }
                        >
                          {isMine ? `${m.author}（我）` : m.author}
                        </span>
                        {m.stance === "bull" && (
                          <span className="rounded-full bg-[var(--color-up-soft)] px-1.5 py-0.2 text-[10px] font-semibold text-[var(--color-up)]">
                            看多
                          </span>
                        )}
                        {m.stance === "bear" && (
                          <span className="rounded-full bg-[var(--color-down-soft)] px-1.5 py-0.2 text-[10px] font-semibold text-[var(--color-down)]">
                            看空
                          </span>
                        )}
                        <span className="tnum">{m.time}</span>
                      </div>
                      <div
                        className={`rounded-lg border px-2.5 py-2 text-[13px] leading-relaxed break-words text-[var(--color-ink)] ${
                          isMine
                            ? "border-[var(--color-line)] bg-[var(--color-surface)]"
                            : "border-[var(--color-line-soft)] bg-[var(--color-surface2)]"
                        }`}
                      >
                        <ChatTextWithStocks
                          text={m.text}
                          onPickStock={(code) => openStockDrawer(code)}
                        />
                      </div>
                    </div>
                  );
                })
              )}
            </div>

            {/* 底部输入栏 */}
            <form
              onSubmit={handleSubmit}
              className="space-y-2 border-t border-[var(--color-line-soft)] bg-[var(--color-surface)] p-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-1" role="group" aria-label="选择观点">
                  {(
                    [
                      { key: "neutral", label: "常规" },
                      { key: "bull", label: "看多" },
                      { key: "bear", label: "看空" },
                    ] as const
                  ).map((item) => {
                    const active = stance === item.key;
                    let activeCls =
                      "border-[var(--color-line)] bg-[var(--color-surface2)] text-[var(--color-ink-soft)]";
                    if (active && item.key === "neutral") {
                      activeCls =
                        "border-[var(--color-ink)] bg-[var(--color-ink)] font-semibold text-[var(--color-bg)]";
                    } else if (active && item.key === "bull") {
                      activeCls =
                        "border-[var(--color-up)] bg-[var(--color-up-soft)] font-semibold text-[var(--color-up)]";
                    } else if (active && item.key === "bear") {
                      activeCls =
                        "border-[var(--color-down)] bg-[var(--color-down-soft)] font-semibold text-[var(--color-down)]";
                    }
                    return (
                      <button
                        key={item.key}
                        type="button"
                        onClick={() => setStance(item.key)}
                        className={`rounded-full border px-2.5 py-0.5 text-[11px] transition-colors ${activeCls}`}
                      >
                        {item.label}
                      </button>
                    );
                  })}
                </div>

                <button
                  type="button"
                  onClick={() => {
                    const next = !syncDanmaku;
                    setSyncDanmaku(next);
                    if (next && input.length > 45) {
                      setInput((v) => v.slice(0, 45));
                    }
                  }}
                  aria-pressed={syncDanmaku}
                  className={`rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition-colors ${
                    syncDanmaku
                      ? "border-[var(--color-ink)] bg-[var(--color-ink)] text-[var(--color-bg)]"
                      : "border-[var(--color-line)] bg-[var(--color-surface2)] text-[var(--color-ink-soft)]"
                  }`}
                >
                  {syncDanmaku ? "✓ 同步发弹幕" : "仅发聊天室"}
                </button>
              </div>

              <div className="flex items-center gap-2">
                <input
                  ref={inputRef}
                  type="text"
                  value={input}
                  onChange={(e) => {
                    clearError();
                    setInput(e.target.value.slice(0, maxLen));
                  }}
                  maxLength={maxLen}
                  placeholder="聊聊盘面或输入 6 位股票代码…"
                  aria-label="聊天室消息输入框"
                  className="h-9 min-w-0 flex-1 rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] px-3.5 text-xs text-[var(--color-ink)] placeholder:text-[var(--color-ink-faint)] focus:border-[var(--color-accent)] focus:bg-[var(--color-surface)] focus:outline-none"
                />
                <button
                  type="submit"
                  disabled={sending || !input.trim()}
                  className="inline-flex h-9 shrink-0 items-center gap-1 rounded-full bg-[var(--color-accent)] px-4 text-xs font-semibold text-[#fcfcfd] transition-colors hover:bg-[var(--color-accent-strong)] disabled:opacity-45"
                >
                  <PaperPlaneRight size={13} weight="bold" />
                  <span>发送</span>
                </button>
              </div>

              <div className="flex items-center justify-between text-[11px] text-[var(--color-ink-faint)]">
                <span className={errorText ? "font-medium text-[var(--color-up)]" : ""}>
                  {errorText || "仅实时同屏交流，刷新后仅保留近期 30 条"}
                </span>
                <span className="tnum">
                  {input.length} / {maxLen}
                </span>
              </div>
            </form>
          </motion.section>
        )}
      </AnimatePresence>
    </>
  );
}
