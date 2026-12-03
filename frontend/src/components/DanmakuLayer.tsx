/** 动态弹幕展示层 — 仅登录后渲染，支持「顶条轨道 / 顶部2轨飘屏 / 关闭」三种模式。 */
import { useEffect, useRef, useState } from "react";
import { PaperPlaneRight } from "@phosphor-icons/react";
import { useChatDanmaku, type ChatMessage } from "./ChatDanmakuProvider";
import { useStockDrawer } from "./StockDrawerProvider";

interface FlyingBubble {
  uid: string;
  msg: ChatMessage;
  lane: 0 | 1;
  startPx: number;
  endPx: number;
  durationSec: number;
  isMine: boolean;
}

const CODE_TOKEN_RE = /(\$?(?:60|00|30|68|8[0-9]|51|56|58|15|16)\d{4})/g;

function BubbleTextWithStocks({
  text,
  onPickStock,
}: {
  text: string;
  onPickStock: (code: string) => void;
}) {
  const parts = text.split(CODE_TOKEN_RE);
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
              className="mx-0.5 inline-flex items-center rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] px-1.5 py-0.2 font-mono text-[11px] font-medium text-[var(--color-ink)] transition-colors hover:border-[var(--color-ink)]"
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

export default function DanmakuLayer() {
  const {
    enabled,
    dmMode,
    onlineCount,
    selfUserId,
    sendMessage,
    subscribeDanmaku,
    docked,
    setChatOpen,
  } = useChatDanmaku();
  const { open: openStockDrawer } = useStockDrawer();

  const [bubbles, setBubbles] = useState<FlyingBubble[]>([]);
  const [quickInput, setQuickInput] = useState("");
  const [sending, setSending] = useState(false);

  const stageRef = useRef<HTMLDivElement>(null);
  const ribbonFreeAtRef = useRef(0);
  const floatFreeAtRef = useRef<[number, number]>([0, 0]);
  const seqRef = useRef(0);
  const timersRef = useRef<number[]>([]);

  // 切换模式或退出时清空屏幕气泡
  useEffect(() => {
    setBubbles([]);
    ribbonFreeAtRef.current = 0;
    floatFreeAtRef.current = [0, 0];
    timersRef.current.forEach((t) => window.clearTimeout(t));
    timersRef.current = [];
  }, [dmMode, enabled]);

  useEffect(() => {
    if (!enabled || dmMode === "off") return;

    return subscribeDanmaku((msg) => {
      const stageWidth = stageRef.current?.clientWidth || 780;
      const estWidth = Math.min(460, Math.max(180, msg.text.length * 13 + 120));
      const durationSec = dmMode === "ribbon" ? 14 : 12;
      const speedPxPerMs = (stageWidth + estWidth + 60) / (durationSec * 1000);
      const needClearMs = Math.ceil((estWidth + 32) / speedPxPerMs);
      const now = Date.now();
      const isMine = Boolean(selfUserId && msg.user_id === selfUserId);

      let delayMs = 0;
      let lane: 0 | 1 = 0;

      if (dmMode === "ribbon") {
        const earliest = isMine ? now : Math.max(now, ribbonFreeAtRef.current);
        delayMs = Math.max(0, earliest - now);
        ribbonFreeAtRef.current = now + delayMs + needClearMs;
      } else {
        const free = floatFreeAtRef.current;
        lane = free[0] <= free[1] ? 0 : 1;
        const earliest = isMine ? now : Math.max(now, free[lane]);
        delayMs = Math.max(0, earliest - now);
        free[lane] = now + delayMs + needClearMs;
      }

      const fire = () => {
        const currentWidth = stageRef.current?.clientWidth || stageWidth;
        const uid = `dm-${msg.id}-${++seqRef.current}`;
        setBubbles((prev) => [
          ...prev.slice(-24),
          {
            uid,
            msg,
            lane,
            startPx: currentWidth + 20,
            endPx: -Math.max(400, estWidth + 60),
            durationSec,
            isMine,
          },
        ]);
      };

      if (delayMs > 0) {
        const t = window.setTimeout(fire, delayMs);
        timersRef.current.push(t);
      } else {
        fire();
      }
    });
  }, [enabled, dmMode, selfUserId, subscribeDanmaku]);

  if (!enabled || dmMode === "off") return null;

  async function handleQuickSend(e: React.FormEvent) {
    e.preventDefault();
    const clean = quickInput.trim();
    if (!clean || sending) return;
    setSending(true);
    try {
      await sendMessage(clean, "neutral", true);
      setQuickInput("");
    } catch {
      /* 错误提示由聊天室上下文展示 */
    } finally {
      setSending(false);
    }
  }

  const removeBubble = (uid: string) => {
    setBubbles((prev) => prev.filter((b) => b.uid !== uid));
  };

  if (dmMode === "ribbon") {
    return (
      <div
        className="sticky top-[6.5rem] z-30 flex h-11 items-center gap-2.5 border-b border-[var(--color-line-soft)] bg-[var(--color-surface2)]/95 px-4 backdrop-blur-sm sm:px-6 lg:px-8"
        aria-label="盘中实时弹幕轨道"
      >
        <button
          type="button"
          onClick={() => setChatOpen(true)}
          className="inline-flex shrink-0 items-center gap-1.5 rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-ink)] hover:text-[var(--color-ink)]"
          title="打开盘中聊天室"
        >
          <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[var(--color-down)]" />
          <span className="tnum">{onlineCount || 1} 人在线</span>
        </button>

        <div
          ref={stageRef}
          className="relative h-8 flex-1 overflow-hidden [mask-image:linear-gradient(to_right,transparent,black_20px,black_calc(100%-20px),transparent)]"
        >
          {bubbles.length === 0 && (
            <div className="flex h-full items-center text-xs text-[var(--color-ink-faint)]">
              盘中实时弹幕已开启 · 悬停可暂停 · 输入 6 位代码可点击看K线
            </div>
          )}
          {bubbles.map((b) => (
            <div
              key={b.uid}
              onAnimationEnd={() => removeBubble(b.uid)}
              style={
                {
                  "--dm-start": `${b.startPx}px`,
                  "--dm-end": `${b.endPx}px`,
                  "--dm-duration": `${b.durationSec}s`,
                } as React.CSSProperties
              }
              className={`easystock-dm-pill absolute top-0.5 left-0 inline-flex h-7 items-center gap-1.5 rounded-full border px-3 text-xs whitespace-nowrap shadow-xs select-none ${
                b.isMine
                  ? "border-[var(--color-ink)] bg-[var(--color-surface)] font-medium text-[var(--color-ink)]"
                  : "border-[var(--color-line)] bg-[var(--color-surface)]/95 text-[var(--color-ink)]"
              }`}
            >
              {b.isMine && (
                <span className="rounded-full bg-[var(--color-ink)] px-1.5 py-0.2 text-[10px] font-semibold text-[var(--color-bg)]">
                  我
                </span>
              )}
              <span className="font-medium text-[var(--color-ink-faint)]">{b.msg.author}:</span>
              {b.msg.stance === "bull" && (
                <span className="rounded-full bg-[var(--color-up-soft)] px-1.5 py-0.2 text-[10px] font-semibold text-[var(--color-up)]">
                  看多
                </span>
              )}
              {b.msg.stance === "bear" && (
                <span className="rounded-full bg-[var(--color-down-soft)] px-1.5 py-0.2 text-[10px] font-semibold text-[var(--color-down)]">
                  看空
                </span>
              )}
              <span>
                <BubbleTextWithStocks text={b.msg.text} onPickStock={(code) => openStockDrawer(code)} />
              </span>
            </div>
          ))}
        </div>

        <form onSubmit={handleQuickSend} className="hidden shrink-0 items-center gap-1.5 md:flex">
          <input
            type="text"
            value={quickInput}
            onChange={(e) => setQuickInput(e.target.value)}
            maxLength={45}
            placeholder="发一句弹幕，回车直出…"
            aria-label="快捷发送弹幕"
            className="h-7.5 w-44 rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] px-3 text-xs text-[var(--color-ink)] placeholder:text-[var(--color-ink-faint)] focus:border-[var(--color-ink)] focus:outline-none"
          />
          <button
            type="submit"
            disabled={sending || !quickInput.trim()}
            className="inline-flex h-7.5 items-center gap-1 rounded-full bg-[var(--color-ink)] px-3 text-xs font-medium text-[var(--color-bg)] transition-opacity hover:opacity-88 disabled:opacity-40"
          >
            <PaperPlaneRight size={12} weight="bold" />
            <span>发送</span>
          </button>
        </form>
      </div>
    );
  }

  // 模式：顶部 2 轨轻盈飘屏（仅占用顶部 76px 安全区，容器 pointer-events: none 不遮挡下方操作）
  return (
    <div
      ref={stageRef}
      className={`pointer-events-none fixed top-[110px] left-0 z-35 h-[76px] overflow-hidden lg:left-[232px] ${
        docked ? "right-0 xl:right-[396px]" : "right-0"
      }`}
      aria-label="顶部飘屏弹幕安全区"
    >
      {bubbles.map((b) => (
        <div
          key={b.uid}
          onAnimationEnd={() => removeBubble(b.uid)}
          style={
            {
              top: b.lane === 1 ? "40px" : "4px",
              "--dm-start": `${b.startPx}px`,
              "--dm-end": `${b.endPx}px`,
              "--dm-duration": `${b.durationSec}s`,
            } as React.CSSProperties
          }
          className={`easystock-dm-pill pointer-events-auto absolute left-0 inline-flex h-7 items-center gap-1.5 rounded-full border px-3 text-xs whitespace-nowrap backdrop-blur-md select-none ${
            b.isMine
              ? "border-[var(--color-ink)] bg-[var(--color-surface)]/95 font-medium text-[var(--color-ink)]"
              : "border-[var(--color-line)] bg-[var(--color-surface)]/85 text-[var(--color-ink)]"
          }`}
        >
          {b.isMine && (
            <span className="rounded-full bg-[var(--color-ink)] px-1.5 py-0.2 text-[10px] font-semibold text-[var(--color-bg)]">
              我
            </span>
          )}
          <span className="font-medium text-[var(--color-ink-faint)]">{b.msg.author}:</span>
          {b.msg.stance === "bull" && (
            <span className="rounded-full bg-[var(--color-up-soft)] px-1.5 py-0.2 text-[10px] font-semibold text-[var(--color-up)]">
              看多
            </span>
          )}
          {b.msg.stance === "bear" && (
            <span className="rounded-full bg-[var(--color-down-soft)] px-1.5 py-0.2 text-[10px] font-semibold text-[var(--color-down)]">
              看空
            </span>
          )}
          <span>
            <BubbleTextWithStocks text={b.msg.text} onPickStock={(code) => openStockDrawer(code)} />
          </span>
        </div>
      ))}
    </div>
  );
}
