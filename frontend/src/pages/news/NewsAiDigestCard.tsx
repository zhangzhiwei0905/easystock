import { useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { ArrowClockwise, Sparkle } from "@phosphor-icons/react";
import { api, ApiError } from "../../api/client";
import Markdown from "../../components/Markdown";
import { Card, CardHead, Loading } from "../../components/ui";

type DigestScope = "all" | "important" | "mine";

interface DigestResp {
  ok: boolean;
  digest?: string;
  generated_at?: string;
  news_count?: number;
  cached?: boolean;
  scope?: DigestScope;
  error?: string;
}

const SCOPE_OPTIONS: { key: DigestScope; label: string }[] = [
  { key: "all", label: "全部要闻" },
  { key: "important", label: "仅标红" },
  { key: "mine", label: "与我相关" },
];

export default function NewsAiDigestCard({
  loggedIn,
  mineMatchedCount,
}: {
  loggedIn: boolean;
  mineMatchedCount: number;
}) {
  const [scope, setScope] = useState<DigestScope>("all");
  const [state, setState] = useState<"idle" | "loading" | "done" | "error">("idle");
  const [result, setResult] = useState<DigestResp | null>(null);
  const [err, setErr] = useState("");

  async function run(force = false) {
    if (state === "loading") return;
    if (scope === "mine" && !loggedIn) {
      setErr("请先登录后再生成「与我相关」速览");
      setState("error");
      return;
    }
    setState("loading");
    setErr("");
    try {
      const resp = await api.post<DigestResp>("/api/news/ai-digest", { scope, force });
      if (resp.ok && resp.digest) {
        setResult(resp);
        setState("done");
      } else {
        setErr(resp.error || "生成失败");
        setState("error");
      }
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "生成失败，请稍后重试");
      setState("error");
    }
  }

  return (
    <Card>
      <CardHead
        title={
          <span className="inline-flex items-center gap-1.5">
            <Sparkle size={16} weight="fill" className="text-[var(--color-ink)]" />
            <span>AI 要闻速览</span>
          </span>
        }
        desc="DeepSeek 提炼催化主线、受益方向与风险信号（30 分钟缓存）"
      />

      <div className="space-y-3 border-t border-[var(--color-line-soft)] px-4 py-3.5 sm:px-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1 rounded-2xl border border-[var(--color-line)] bg-[var(--color-surface2)] p-1 sm:rounded-full">
            {SCOPE_OPTIONS.map((opt) => {
              const disabled = opt.key === "mine" && !loggedIn;
              const active = scope === opt.key;
              return (
                <button
                  key={opt.key}
                  type="button"
                  disabled={disabled}
                  title={disabled ? "登录后可生成持仓/自选相关速览" : undefined}
                  onClick={() => {
                    setScope(opt.key);
                    setErr("");
                  }}
                  className={`relative rounded-full px-3 py-1 text-xs font-medium transition-colors active:scale-[0.98] ${
                    active
                      ? "text-[var(--color-bg)]"
                      : "text-[var(--color-ink-soft)] hover:text-[var(--color-ink)]"
                  } disabled:cursor-not-allowed disabled:opacity-45`}
                >
                  {active && (
                    <motion.span
                      layoutId="news-digest-scope"
                      transition={{ type: "spring", stiffness: 520, damping: 38 }}
                      className="absolute inset-0 rounded-full bg-[var(--color-ink)]"
                    />
                  )}
                  <span className="relative z-10">
                    {opt.label}
                    {opt.key === "mine" && loggedIn && mineMatchedCount > 0 && `(${mineMatchedCount})`}
                  </span>
                </button>
              );
            })}
          </div>

          <button
            type="button"
            disabled={state === "loading"}
            onClick={() => run(state === "done")}
            className="inline-flex min-h-8 items-center gap-1.5 rounded-full bg-[var(--color-ink)] px-4 text-xs font-medium text-[var(--color-bg)] transition-opacity hover:opacity-85 active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-50"
          >
            {state === "done" ? <ArrowClockwise size={13} /> : <Sparkle size={13} weight="fill" />}
            <span>{state === "done" ? "重新生成" : "生成速览"}</span>
          </button>
        </div>

        {state === "idle" && (
          <p className="text-xs leading-5 text-[var(--color-ink-faint)]">
            点击「生成速览」，由 DeepSeek 梳理当前热点催化主线与受益/承压方向。
          </p>
        )}

        {state === "loading" && <Loading label="正在提炼最新快讯脉络，约需十几秒" />}

        {state === "error" && (
          <p className="rounded-lg border border-[var(--color-up)]/30 bg-[var(--color-up-soft)] px-3 py-2 text-xs text-[var(--color-up)]">
            {err}
          </p>
        )}

        <AnimatePresence mode="wait">
          {state === "done" && result?.digest && (
            <motion.div
              key={result.generated_at || "digest"}
              initial={{ opacity: 0, y: 4 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.18, ease: "easeOut" }}
              className="space-y-2.5"
            >
              <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--color-ink-faint)]">
                {result.generated_at && <span className="tnum">生成 {result.generated_at}</span>}
                {result.news_count != null && <span>· 基于 {result.news_count} 条快讯</span>}
                {result.cached && <span>· 缓存复用</span>}
              </div>
              <div className="rounded-lg border border-[var(--color-line-soft)] bg-[var(--color-surface2)]/60 p-3">
                <Markdown>{result.digest}</Markdown>
              </div>
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    </Card>
  );
}
