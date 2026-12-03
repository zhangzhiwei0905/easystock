/**
 * 右下角 AI 金融助手聊天挂件 — ElevenLabs Agent（文字问答 + 语音播报）。
 *
 * 对话由后端全权代理（Chat API）：建会话 POST /api/agent/conversations，
 * 提问 POST /api/agent/conversations/{id}/messages 同步拿回答——浏览器全程
 * 只访问本站，不与 ElevenLabs 直连（境内网络直连会被中断）。多轮上下文由
 * ElevenLabs 按 conversation_id 保持；关闭面板即丢弃，重开=新会话。
 * 开场白每次打开面板时从 /api/agent/status 动态刷新（控制台改完发布后，
 * 最迟 5 分钟生效；失败回退本地默认文案）。语音播报走后端 TTS 合成
 * （ElevenLabs 真实音色，动态取 Agent 控制台配置），失败回退系统 TTS。
 * 后端未配置（enabled=false）时气泡不渲染。
 */
import { useCallback, useEffect, useRef, useState } from "react";
import {
  ChatCircleDots,
  X,
  SpeakerHigh,
  SpeakerSlash,
  PaperPlaneRight,
  Robot,
} from "@phosphor-icons/react";
import { api } from "../api/client";

type ChatLine = { id: number; role: "user" | "ai"; text: string };
type AgentStatus = { enabled: boolean; greeting: string | null };

const DEFAULT_GREETING =
  "你好呀！我是 EasyStock 的 AI 金融助手，投资里的概念、指标、规则都可以问我，比如「市盈率怎么看」「北交所和科创板有什么区别」。";

export default function AgentChat() {
  const [enabled, setEnabled] = useState<boolean | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .get<AgentStatus>("/api/agent/status")
      .then((s) => {
        if (!cancelled) setEnabled(s.enabled);
      })
      .catch(() => {
        if (!cancelled) setEnabled(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (!enabled) return null;
  return <AgentChatPanel />;
}

/** 系统 TTS 兜底（ElevenLabs 合成失败时使用）。 */
function speakSystem(text: string, handlers: { onStart: () => void; onEnd: () => void }) {
  if (typeof window === "undefined" || !("speechSynthesis" in window)) return;
  const synth = window.speechSynthesis;
  synth.cancel();
  const utterance = new SpeechSynthesisUtterance(text);
  const zhVoice = synth.getVoices().find((v) => v.lang.toLowerCase().startsWith("zh"));
  if (zhVoice) utterance.voice = zhVoice;
  utterance.lang = zhVoice?.lang ?? "zh-CN";
  utterance.rate = 1.05;
  utterance.onstart = handlers.onStart;
  utterance.onend = handlers.onEnd;
  utterance.onerror = handlers.onEnd;
  synth.speak(utterance);
}

function AgentChatPanel() {
  const [open, setOpen] = useState(false);
  const [lines, setLines] = useState<ChatLine[]>([]);
  const [input, setInput] = useState("");
  const [muted, setMuted] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const idRef = useRef(0);
  const conversationRef = useRef<string | null>(null);
  const greetingRef = useRef(DEFAULT_GREETING);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const mutedRef = useRef(muted);
  mutedRef.current = muted;

  const stopSpeaking = useCallback(() => {
    const audio = audioRef.current;
    if (audio) {
      audio.onended = null;
      audio.onpause = null;
      audio.pause();
      audioRef.current = null;
    }
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    setSpeaking(false);
  }, []);

  /** 播报：后端 ElevenLabs 合成（Agent 真实音色），失败回退系统 TTS。 */
  const speakReply = useCallback(async (text: string) => {
    stopSpeaking();
    let played = false;
    try {
      const resp = await fetch("/api/agent/tts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text }),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      if (mutedRef.current) {
        URL.revokeObjectURL(url);
        return;
      }
      const audio = new Audio(url);
      audioRef.current = audio;
      audio.onplay = () => setSpeaking(true);
      audio.onpause = () => setSpeaking(false);
      audio.onended = () => {
        setSpeaking(false);
        URL.revokeObjectURL(url);
      };
      audio.onerror = () => {
        setSpeaking(false);
        URL.revokeObjectURL(url);
      };
      await audio.play();
      played = true;
    } catch {
      // 合成/播放失败 → 系统音色兜底
    }
    if (!played && !mutedRef.current) {
      speakSystem(text, { onStart: () => setSpeaking(true), onEnd: () => setSpeaking(false) });
    }
  }, [stopSpeaking]);

  const openPanel = useCallback(() => {
    setOpen(true);
    setLines([{ id: 0, role: "ai", text: greetingRef.current }]);
    setInput("");
    setError(null);
    conversationRef.current = null; // 每次打开=新会话（首次提问时才创建）
    // 刷新开场白（后端 5 分钟缓存）；面板已有对话时不打扰
    void api
      .get<AgentStatus>("/api/agent/status")
      .then((s) => {
        if (!s.greeting) return;
        greetingRef.current = s.greeting;
        setLines((prev) =>
          prev.length === 1 && prev[0].id === 0
            ? [{ id: 0, role: "ai", text: s.greeting as string }]
            : prev,
        );
      })
      .catch(() => {});
  }, []);

  const closePanel = useCallback(() => {
    setOpen(false);
    stopSpeaking();
    setInput("");
    setError(null);
    conversationRef.current = null; // 关闭即丢弃会话；重开=新对话
  }, [stopSpeaking]);

  useEffect(() => {
    if (!open) return;
    inputRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") closePanel();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [open, closePanel]);

  useEffect(() => {
    const el = listRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [lines, pending, error]);

  const ask = useCallback(async (text: string) => {
    setPending(true);
    setError(null);
    try {
      // 会话懒创建：首次提问才建（开关面板不浪费额度）
      if (!conversationRef.current) {
        const conv = await api.post<{ conversation_id: string }>("/api/agent/conversations");
        conversationRef.current = conv.conversation_id;
      }
      const resp = await api.post<{ reply: string }>(
        `/api/agent/conversations/${conversationRef.current}/messages`,
        { text },
      );
      setLines((prev) => [...prev, { id: ++idRef.current, role: "ai", text: resp.reply }]);
      if (!mutedRef.current) void speakReply(resp.reply);
    } catch (e) {
      // 会话可能已失效（过期/上游重建），丢弃后下次提问自动新建
      conversationRef.current = null;
      setError(e instanceof Error ? e.message : "AI 助手暂时没能回答");
    } finally {
      setPending(false);
    }
  }, [speakReply]);

  const send = useCallback(() => {
    const text = input.trim();
    if (!text || pending) return;
    setLines((prev) => [...prev, { id: ++idRef.current, role: "user", text }]);
    setInput("");
    void ask(text);
  }, [ask, input, pending]);

  const retry = useCallback(() => {
    const lastUser = [...lines].reverse().find((l) => l.role === "user");
    if (!lastUser || pending) return;
    void ask(lastUser.text);
  }, [ask, lines, pending]);

  const toggleMute = () => {
    if (!muted) {
      stopSpeaking();
      setMuted(true);
    } else {
      setMuted(false);
      const lastAi = [...lines].reverse().find((l) => l.role === "ai" && l.id !== 0);
      if (lastAi) void speakReply(lastAi.text); // 后端有音频缓存，重播不重复计费
    }
  };

  if (!open) {
    return (
      <button
        type="button"
        onClick={openPanel}
        aria-label="打开 AI 金融助手"
        title="AI 金融助手"
        className="fixed bottom-[max(1.25rem,env(safe-area-inset-bottom))] right-4 z-40 grid size-14 place-items-center rounded-full bg-[var(--color-accent)] text-white shadow-[var(--shadow-popover)] transition-transform duration-150 hover:scale-105"
      >
        <ChatCircleDots size={26} />
      </button>
    );
  }

  return (
    <section
      role="dialog"
      aria-label="AI 金融助手"
      className="fixed bottom-[max(1.25rem,env(safe-area-inset-bottom))] right-4 z-40 flex h-[min(34rem,calc(100dvh-6.5rem))] w-[min(24.5rem,calc(100vw-2rem))] flex-col overflow-hidden rounded-2xl border border-[var(--color-line)] bg-[var(--color-surface)] shadow-[var(--shadow-popover)]"
    >
      <header className="flex h-13 items-center gap-2 border-b border-[var(--color-line-soft)] px-3.5">
        <Robot size={19} className="text-[var(--color-accent)]" aria-hidden="true" />
        <span className="text-sm font-semibold text-[var(--color-ink)]">AI 金融助手</span>
        {speaking && !muted && (
          <span className="animate-pulse text-xs text-[var(--color-accent-strong)]">播报中…</span>
        )}
        <div className="ml-auto flex items-center gap-1">
          <button
            type="button"
            onClick={toggleMute}
            aria-label={muted ? "开启语音播报" : "静音"}
            title={muted ? "开启语音播报" : "静音"}
            className="grid size-9 place-items-center rounded-lg text-[var(--color-ink-soft)] transition-colors hover:bg-[var(--color-surface2)] hover:text-[var(--color-ink)]"
          >
            {muted ? <SpeakerSlash size={17} /> : <SpeakerHigh size={17} />}
          </button>
          <button
            type="button"
            onClick={closePanel}
            aria-label="关闭 AI 金融助手"
            className="grid size-9 place-items-center rounded-lg text-[var(--color-ink-soft)] transition-colors hover:bg-[var(--color-surface2)] hover:text-[var(--color-ink)]"
          >
            <X size={18} />
          </button>
        </div>
      </header>

      <div ref={listRef} className="flex-1 space-y-2.5 overflow-y-auto px-3.5 py-3.5">
        {lines.map((line) => (
          <div
            key={line.id}
            className={
              line.role === "user"
                ? "ml-auto max-w-[85%] rounded-2xl rounded-br-md bg-[var(--color-accent)] px-3.5 py-2 text-sm leading-relaxed whitespace-pre-wrap break-words text-white"
                : "mr-auto max-w-[85%] rounded-2xl rounded-bl-md bg-[var(--color-surface2)] px-3.5 py-2 text-sm leading-relaxed whitespace-pre-wrap break-words text-[var(--color-ink)]"
            }
          >
            {line.text}
          </div>
        ))}
        {pending && lines.at(-1)?.role === "user" && (
          <div className="mr-auto flex gap-1 rounded-2xl rounded-bl-md bg-[var(--color-surface2)] px-3.5 py-2.5">
            <i className="size-1.5 animate-bounce rounded-full bg-[var(--color-ink-faint)]" />
            <i className="size-1.5 animate-bounce rounded-full bg-[var(--color-ink-faint)] [animation-delay:120ms]" />
            <i className="size-1.5 animate-bounce rounded-full bg-[var(--color-ink-faint)] [animation-delay:240ms]" />
          </div>
        )}
        {error && (
          <div className="rounded-xl border border-[var(--color-line)] px-3 py-2.5 text-center text-xs text-[var(--color-ink-soft)]">
            {error}，
            <button type="button" onClick={retry} className="font-medium text-[var(--color-accent-strong)] hover:underline">
              重试
            </button>
          </div>
        )}
      </div>

      <div className="flex items-end gap-2 border-t border-[var(--color-line-soft)] p-3">
        <input
          ref={inputRef}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              send();
            }
          }}
          placeholder="问点金融问题，如：PEG 是什么？"
          disabled={pending}
          aria-label="输入问题"
          className="min-h-11 flex-1 rounded-xl border border-[var(--color-line)] bg-[var(--color-bg)] px-3.5 text-sm text-[var(--color-ink)] outline-none transition-colors placeholder:text-[var(--color-ink-faint)] focus:border-[var(--color-accent)]/60 disabled:opacity-60"
        />
        <button
          type="button"
          onClick={send}
          disabled={pending || input.trim().length === 0}
          aria-label="发送"
          className="grid size-11 shrink-0 place-items-center rounded-xl bg-[var(--color-accent)] text-white transition-opacity disabled:opacity-40"
        >
          <PaperPlaneRight size={18} weight="bold" />
        </button>
      </div>
    </section>
  );
}
