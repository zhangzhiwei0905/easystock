import { useCallback, useEffect, useState } from "react";
import { ArrowCounterClockwise, FloppyDisk, WarningCircle } from "@phosphor-icons/react";
import { adminApi, type PromptItem } from "../../api/admin";
import { ApiError } from "../../api/client";
import { Card, CardHead, ErrorBox, Loading, Pill } from "../../components/ui";

export default function AdminPromptsTab() {
  const [prompts, setPrompts] = useState<PromptItem[]>([]);
  const [selectedScene, setSelectedScene] = useState<string>("");
  const [draft, setDraft] = useState("");
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const resp = await adminApi.getPrompts();
      setPrompts(resp.prompts);
      if (resp.prompts.length > 0) {
        const first = resp.prompts[0];
        setSelectedScene((prev) => prev || first.scene);
        setDraft((prev) => prev || first.system_prompt);
      }
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "加载提示词列表失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const current = prompts.find((p) => p.scene === selectedScene) || prompts[0] || null;

  function selectPrompt(item: PromptItem) {
    setSelectedScene(item.scene);
    setDraft(item.system_prompt);
    setNotice(null);
  }

  async function handleSave() {
    if (!current || busy) return;
    setBusy(true);
    setNotice(null);
    try {
      const res = await adminApi.savePrompt(current.scene, draft);
      setPrompts((prev) => prev.map((p) => (p.scene === current.scene ? res.prompt : p)));
      setDraft(res.prompt.system_prompt);
      setNotice({ ok: true, text: `「${current.label}」提示词已保存并热生效` });
    } catch (e) {
      setNotice({ ok: false, text: e instanceof ApiError ? e.message : "保存失败" });
    } finally {
      setBusy(false);
    }
  }

  async function handleReset() {
    if (!current || busy) return;
    setBusy(true);
    setNotice(null);
    try {
      const res = await adminApi.resetPrompt(current.scene);
      setPrompts((prev) => prev.map((p) => (p.scene === current.scene ? res.prompt : p)));
      setDraft(res.prompt.system_prompt);
      setNotice({ ok: true, text: `「${current.label}」已恢复默认提示词` });
    } catch (e) {
      setNotice({ ok: false, text: e instanceof ApiError ? e.message : "恢复失败" });
    } finally {
      setBusy(false);
    }
  }

  if (loading) return <Loading label="正在加载提示词配置" />;
  if (err) return <ErrorBox message={err} />;

  const contentGroup = prompts.filter((p) => p.group === "content");
  const structuredGroup = prompts.filter((p) => p.group === "structured");
  const dirty = Boolean(current && draft.trim() !== current.system_prompt.trim());

  return (
    <div className="space-y-4 lg:grid lg:grid-cols-[300px_minmax(0,1fr)] lg:items-start lg:gap-4 lg:space-y-0">
      {/* 左侧场景列表 */}
      <Card>
        <CardHead title="AI 场景列表" desc="点击左侧场景即可在线修改系统提示词" />
        <div className="space-y-3 border-t border-[var(--color-line-soft)] p-3">
          <div>
            <p className="px-2 pb-1.5 text-[11px] font-medium text-[var(--color-ink-faint)]">
              内容生成类（可自由优化）
            </p>
            <div className="space-y-1">
              {contentGroup.map((p) => {
                const active = current?.scene === p.scene;
                return (
                  <button
                    key={p.scene}
                    type="button"
                    onClick={() => selectPrompt(p)}
                    className={`flex w-full items-center justify-between gap-2 rounded-lg border px-3 py-2 text-left text-xs transition-colors ${
                      active
                        ? "border-[var(--color-accent)]/40 bg-[var(--color-accent-soft)] font-semibold text-[var(--color-accent-strong)]"
                        : "border-transparent text-[var(--color-ink-soft)] hover:bg-[var(--color-surface2)] hover:text-[var(--color-ink)]"
                    }`}
                  >
                    <span className="truncate">{p.label}</span>
                    {p.is_custom && <Pill tone="gold">自定义</Pill>}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="border-t border-[var(--color-line-soft)] pt-3">
            <p className="px-2 pb-1.5 text-[11px] font-medium text-[var(--color-ink-faint)]">
              结构化输出类（慎改格式）
            </p>
            <div className="space-y-1">
              {structuredGroup.map((p) => {
                const active = current?.scene === p.scene;
                return (
                  <button
                    key={p.scene}
                    type="button"
                    onClick={() => selectPrompt(p)}
                    className={`flex w-full items-center justify-between gap-2 rounded-lg border px-3 py-2 text-left text-xs transition-colors ${
                      active
                        ? "border-[var(--color-accent)]/40 bg-[var(--color-accent-soft)] font-semibold text-[var(--color-accent-strong)]"
                        : "border-transparent text-[var(--color-ink-soft)] hover:bg-[var(--color-surface2)] hover:text-[var(--color-ink)]"
                    }`}
                  >
                    <span className="truncate">{p.label}</span>
                    {p.is_custom && <Pill tone="gold">自定义</Pill>}
                  </button>
                );
              })}
            </div>
          </div>
        </div>
      </Card>

      {/* 右侧编辑器 */}
      {current && (
        <Card className="min-w-0">
          <CardHead
            title={
              <div className="flex flex-wrap items-center gap-2">
                <span>{current.label}</span>
                <Pill tone={current.is_custom ? "gold" : "default"}>
                  {current.is_custom ? "已自定义" : "系统默认"}
                </Pill>
              </div>
            }
            desc={current.description}
          />
          <div className="space-y-3 border-t border-[var(--color-line-soft)] px-4 py-4 sm:px-5">
            {current.warning && (
              <div className="flex items-start gap-2 rounded-lg border border-[var(--color-gold)]/35 bg-[var(--color-gold-soft)] px-3 py-2 text-xs text-[var(--color-gold)]">
                <WarningCircle size={15} className="mt-0.5 shrink-0" />
                <span>{current.warning}</span>
              </div>
            )}

            <textarea
              rows={12}
              value={draft}
              onChange={(e) => {
                setDraft(e.target.value);
                setNotice(null);
              }}
              className="w-full rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] p-3 font-mono text-xs leading-6 text-[var(--color-ink)] focus:border-[var(--color-accent)] focus:outline-none"
            />

            {notice && (
              <p
                className={`rounded-lg border px-3 py-2 text-xs ${
                  notice.ok
                    ? "border-[var(--color-down)]/35 bg-[var(--color-down-soft)] text-[var(--color-down)]"
                    : "border-[var(--color-up)]/35 bg-[var(--color-up-soft)] text-[var(--color-up)]"
                }`}
              >
                {notice.text}
              </p>
            )}

            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs text-[var(--color-ink-faint)]">
                {current.updated_at ? `上次保存：${current.updated_at}` : `场景键：${current.scene}`}
              </span>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={busy || !current.is_custom}
                  onClick={handleReset}
                  className="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 text-xs font-medium text-[var(--color-ink-soft)] hover:text-[var(--color-ink)] disabled:cursor-not-allowed disabled:opacity-45"
                >
                  <ArrowCounterClockwise size={14} />
                  <span>恢复默认</span>
                </button>
                <button
                  type="button"
                  disabled={busy || !dirty}
                  onClick={handleSave}
                  className="inline-flex min-h-9 items-center gap-1.5 rounded-lg bg-[var(--color-accent)] px-4 text-xs font-medium text-white disabled:cursor-not-allowed disabled:opacity-45"
                >
                  <FloppyDisk size={14} />
                  <span>{busy ? "保存中..." : "保存生效"}</span>
                </button>
              </div>
            </div>
          </div>
        </Card>
      )}
    </div>
  );
}
