import { useState } from "react";
import { api, ApiError } from "../../api/client";
import { Card, CardHead, Loading } from "../../components/ui";
import Markdown from "../../components/Markdown";
import { Sparkle } from "@phosphor-icons/react";

interface SummaryResp {
  ok: boolean;
  summary?: string;
  error?: string;
}

export default function AiSummary({
  code,
  isFund = false,
}: {
  code: string;
  isFund?: boolean;
}) {
  const [state, setState] = useState<"idle" | "loading" | "done" | "error">("idle");
  const [text, setText] = useState("");
  const [err, setErr] = useState("");

  async function run() {
    setState("loading");
    try {
      const r = await api.post<SummaryResp>(`/api/stock/${code}/ai-summary`);
      if (r.ok && r.summary) {
        setText(r.summary);
        setState("done");
      } else {
        setErr(r.error || "生成失败");
        setState("error");
      }
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "生成失败");
      setState("error");
    }
  }

  return (
    <Card>
      <CardHead
        title="AI 综合点评"
        desc={
          isFund
            ? "DeepSeek 基于 IOPV、溢折价、资金流与重仓股生成 · 不构成投资建议"
            : "DeepSeek 基于实时指标生成 · 不构成投资建议"
        }
        right={
          state === "idle" || state === "error" ? (
            <button
              onClick={run}
              className="flex items-center gap-1.5 rounded-lg bg-[var(--color-accent)] px-3 py-1.5 text-sm font-medium text-white transition-transform active:scale-[0.98]"
            >
              <Sparkle size={15} weight="fill" />
              {state === "error" ? "重新生成" : "生成点评"}
            </button>
          ) : null
        }
      />
      <div className="px-5 pb-5">
        {state === "idle" && (
          <p className="text-sm text-[var(--color-ink-faint)]">
            {isFund
              ? "点击「生成点评」让 AI 汇总价格与 IOPV、溢折价、资金流和重仓结构做一段走势分析。"
              : "点击「生成点评」让 AI 汇总估值、资金面、板块题材与财务做一段走势分析。"}
          </p>
        )}
        {state === "loading" && <Loading label="AI 生成中，约需十几秒" />}
        {state === "error" && <p className="text-sm text-[var(--color-up)]">{err}</p>}
        {state === "done" && <Markdown>{text}</Markdown>}
      </div>
    </Card>
  );
}
