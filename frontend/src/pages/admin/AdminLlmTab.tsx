import { useCallback, useEffect, useMemo, useState } from "react";
import {
  CheckCircle,
  CloudArrowDown,
  FloppyDisk,
  Lightning,
  MagnifyingGlass,
  WarningCircle,
} from "@phosphor-icons/react";
import { adminApi, type LlmPublicConfig } from "../../api/admin";
import { ApiError } from "../../api/client";
import { Card, CardHead, ErrorBox, Loading, Pill } from "../../components/ui";

export default function AdminLlmTab({ onUpdated }: { onUpdated?: () => void }) {
  const [config, setConfig] = useState<LlmPublicConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadErr, setLoadErr] = useState<string | null>(null);

  const [providerName, setProviderName] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKeyInput, setApiKeyInput] = useState("");
  const [model, setModel] = useState("");
  const [timeoutSeconds, setTimeoutSeconds] = useState(120);
  const [temperatureStr, setTemperatureStr] = useState("");

  const [models, setModels] = useState<{ id: string; owned_by: string }[]>([]);
  const [modelFilter, setModelFilter] = useState("");
  const [fetchingModels, setFetchingModels] = useState(false);
  const [modelsMsg, setModelsMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<{
    ok: boolean;
    text: string;
    detail?: string;
  } | null>(null);

  const [saving, setSaving] = useState(false);
  const [saveMsg, setSaveMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadErr(null);
    try {
      const cfg = await adminApi.getLlmConfig();
      setConfig(cfg);
      setProviderName(cfg.provider_name);
      setBaseUrl(cfg.base_url);
      setModel(cfg.model);
      setTimeoutSeconds(cfg.timeout_seconds);
      setTemperatureStr(cfg.default_temperature == null ? "" : String(cfg.default_temperature));
      setApiKeyInput("");
    } catch (e) {
      setLoadErr(e instanceof ApiError ? e.message : "加载大模型配置失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const filteredModels = useMemo(() => {
    const q = modelFilter.trim().toLowerCase();
    if (!q) return models;
    return models.filter(
      (m) => m.id.toLowerCase().includes(q) || m.owned_by.toLowerCase().includes(q)
    );
  }, [models, modelFilter]);

  async function handleFetchModels() {
    if (fetchingModels) return;
    setFetchingModels(true);
    setModelsMsg(null);
    try {
      const res = await adminApi.fetchLlmModels({
        base_url: baseUrl.trim(),
        api_key: apiKeyInput.trim() || undefined,
      });
      if (res.ok) {
        setModels(res.models);
        setModelsMsg({
          ok: true,
          text: `已获取 ${res.models.length} 个模型${res.endpoint ? `（${res.endpoint}）` : ""}`,
        });
      } else {
        setModelsMsg({ ok: false, text: res.error || "获取模型失败" });
      }
    } catch (e) {
      setModelsMsg({ ok: false, text: e instanceof ApiError ? e.message : "获取模型失败" });
    } finally {
      setFetchingModels(false);
    }
  }

  async function handleTest() {
    if (testing) return;
    setTesting(true);
    setTestResult(null);
    try {
      const res = await adminApi.testLlm({
        base_url: baseUrl.trim(),
        api_key: apiKeyInput.trim() || undefined,
        model: model.trim(),
      });
      if (res.ok) {
        setTestResult({
          ok: true,
          text: `连接成功 · 耗时 ${res.latency_ms} ms · 模型 ${res.model}`,
          detail: res.reply ? `返回：${res.reply}` : undefined,
        });
      } else {
        setTestResult({
          ok: false,
          text: `连接失败（${res.latency_ms} ms）`,
          detail: res.error || "未知错误",
        });
      }
    } catch (e) {
      setTestResult({
        ok: false,
        text: "测试请求异常",
        detail: e instanceof ApiError ? e.message : "请检查网络或配置",
      });
    } finally {
      setTesting(false);
    }
  }

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    if (saving) return;
    setSaving(true);
    setSaveMsg(null);
    try {
      const parsedTemp =
        temperatureStr.trim() === "" ? null : Number(temperatureStr.trim());
      const res = await adminApi.saveLlmConfig({
        provider_name: providerName.trim(),
        base_url: baseUrl.trim(),
        api_key: apiKeyInput.trim() || undefined,
        model: model.trim(),
        timeout_seconds: Number(timeoutSeconds) || 120,
        default_temperature: parsedTemp,
      });
      setConfig(res.config);
      setApiKeyInput("");
      setSaveMsg({ ok: true, text: "已保存并热生效（无需重启后端，全站 AI 即刻切换）" });
      onUpdated?.();
    } catch (e) {
      setSaveMsg({ ok: false, text: e instanceof ApiError ? e.message : "保存失败" });
    } finally {
      setSaving(false);
    }
  }

  if (loading) return <Loading label="正在加载大模型配置" />;
  if (loadErr) return <ErrorBox message={loadErr} />;
  if (!config) return null;

  return (
    <div className="space-y-4">
      {/* 常见厂商预设 */}
      <Card>
        <CardHead
          title="通用模型接口配置（OpenAI 兼容）"
          desc="全站只保留一套生效配置，保存后立即热生效，支持 DeepSeek、OpenAI 及各类中转或本地模型"
          right={
            <Pill tone={config.has_api_key ? "down" : "up"}>
              {config.has_api_key
                ? `Key 已配置 (${config.api_key_source === "db" ? "后台库" : "环境变量"})`
                : "未配置 Key"}
            </Pill>
          }
        />
        <div className="border-t border-[var(--color-line-soft)] px-4 py-3.5 sm:px-5">
          <p className="mb-2 text-xs text-[var(--color-ink-faint)]">一键填入常见服务商模板：</p>
          <div className="flex flex-wrap gap-2">
            {config.presets.map((preset) => (
              <button
                key={preset.id}
                type="button"
                title={preset.hint}
                onClick={() => {
                  setProviderName(preset.name);
                  setBaseUrl(preset.base_url);
                  setModel(preset.default_model);
                  setModels([]);
                  setModelsMsg(null);
                  setTestResult(null);
                  setSaveMsg(null);
                }}
                className="rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 py-1.5 text-xs font-medium text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-accent)]/50 hover:text-[var(--color-ink)]"
              >
                {preset.name}
              </button>
            ))}
          </div>
        </div>
      </Card>

      {/* 配置表单 */}
      <Card>
        <form onSubmit={handleSave} className="space-y-4 px-4 py-4 sm:px-5">
          <div className="grid gap-4 md:grid-cols-2">
            <div className="space-y-1.5">
              <label className="block text-xs font-medium text-[var(--color-ink-soft)]">
                供应商名称（展示备注）
              </label>
              <input
                type="text"
                value={providerName}
                onChange={(e) => setProviderName(e.target.value)}
                placeholder="例如 DeepSeek 官方 / 中转站"
                className="h-10 w-full rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 text-sm text-[var(--color-ink)] focus:border-[var(--color-accent)] focus:outline-none"
              />
            </div>

            <div className="space-y-1.5">
              <label className="block text-xs font-medium text-[var(--color-ink-soft)]">
                Base URL（支持带或不带 /v1）
              </label>
              <input
                type="text"
                value={baseUrl}
                onChange={(e) => setBaseUrl(e.target.value)}
                placeholder="https://api.deepseek.com"
                className="h-10 w-full rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 text-sm text-[var(--color-ink)] focus:border-[var(--color-accent)] focus:outline-none"
              />
            </div>
          </div>

          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label className="block text-xs font-medium text-[var(--color-ink-soft)]">
                API Key
              </label>
              {config.api_key_masked && (
                <span className="tnum text-xs text-[var(--color-ink-faint)]">
                  当前生效：{config.api_key_masked}（留空保存即继续沿用当前 Key）
                </span>
              )}
            </div>
            <input
              type="password"
              value={apiKeyInput}
              onChange={(e) => setApiKeyInput(e.target.value)}
              placeholder={
                config.has_api_key
                  ? "已配置 Key；如需更换请粘贴新 Key，留空不修改"
                  : "粘贴你的 API Key（本地 Ollama 可留空）"
              }
              autoComplete="new-password"
              className="h-10 w-full rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 text-sm text-[var(--color-ink)] focus:border-[var(--color-accent)] focus:outline-none"
            />
          </div>

          {/* 模型输入 + 获取模型 */}
          <div className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label className="block text-xs font-medium text-[var(--color-ink-soft)]">
                模型名称（Model）
              </label>
              <button
                type="button"
                disabled={fetchingModels}
                onClick={handleFetchModels}
                className="inline-flex min-h-8 items-center gap-1.5 rounded-lg border border-[var(--color-accent)]/40 bg-[var(--color-accent-soft)] px-3 text-xs font-medium text-[var(--color-accent-strong)] hover:border-[var(--color-accent)] disabled:opacity-50"
              >
                <CloudArrowDown size={14} />
                <span>{fetchingModels ? "正在获取模型..." : "获取模型"}</span>
              </button>
            </div>
            <input
              type="text"
              value={model}
              onChange={(e) => setModel(e.target.value)}
              placeholder="例如 deepseek-chat 或点击右上角「获取模型」后选择"
              className="h-10 w-full rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 text-sm text-[var(--color-ink)] focus:border-[var(--color-accent)] focus:outline-none"
            />

            {modelsMsg && (
              <p
                className={`text-xs ${
                  modelsMsg.ok ? "text-[var(--color-down)]" : "text-[var(--color-up)]"
                }`}
              >
                {modelsMsg.text}
              </p>
            )}

            {models.length > 0 && (
              <div className="space-y-2 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)]/70 p-3">
                <div className="relative">
                  <MagnifyingGlass
                    size={14}
                    className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--color-ink-faint)]"
                  />
                  <input
                    type="text"
                    value={modelFilter}
                    onChange={(e) => setModelFilter(e.target.value)}
                    placeholder={`在 ${models.length} 个模型中筛选并点击选择`}
                    className="h-8 w-full rounded border border-[var(--color-line)] bg-[var(--color-surface)] pl-8 pr-3 text-xs text-[var(--color-ink)] focus:border-[var(--color-accent)] focus:outline-none"
                  />
                </div>
                <div className="max-h-48 overflow-y-auto">
                  <div className="flex flex-wrap gap-1.5">
                    {filteredModels.map((m) => {
                      const active = m.id === model.trim();
                      return (
                        <button
                          key={m.id}
                          type="button"
                          onClick={() => setModel(m.id)}
                          className={`rounded-md border px-2.5 py-1 text-xs transition-colors ${
                            active
                              ? "border-[var(--color-accent)] bg-[var(--color-accent)] font-semibold text-white"
                              : "border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-soft)] hover:border-[var(--color-accent)]/50 hover:text-[var(--color-ink)]"
                          }`}
                        >
                          {m.id}
                        </button>
                      );
                    })}
                    {filteredModels.length === 0 && (
                      <span className="text-xs text-[var(--color-ink-faint)]">无匹配模型</span>
                    )}
                  </div>
                </div>
              </div>
            )}
          </div>

          <div className="grid gap-4 md:grid-cols-2">
            <div className="space-y-1.5">
              <label className="block text-xs font-medium text-[var(--color-ink-soft)]">
                请求超时（10~300 秒）
              </label>
              <input
                type="number"
                min={10}
                max={300}
                value={timeoutSeconds}
                onChange={(e) => setTimeoutSeconds(Number(e.target.value) || 120)}
                className="tnum h-10 w-full rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 text-sm text-[var(--color-ink)] focus:border-[var(--color-accent)] focus:outline-none"
              />
            </div>

            <div className="space-y-1.5">
              <label className="block text-xs font-medium text-[var(--color-ink-soft)]">
                全局默认温度（0~2，留空按各场景默认值）
              </label>
              <input
                type="text"
                value={temperatureStr}
                onChange={(e) => setTemperatureStr(e.target.value)}
                placeholder="留空=按场景默认值（推荐）"
                className="tnum h-10 w-full rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 text-sm text-[var(--color-ink)] focus:border-[var(--color-accent)] focus:outline-none"
              />
            </div>
          </div>

          {testResult && (
            <div
              className={`rounded-lg border px-3.5 py-2.5 text-xs ${
                testResult.ok
                  ? "border-[var(--color-down)]/35 bg-[var(--color-down-soft)] text-[var(--color-down)]"
                  : "border-[var(--color-up)]/35 bg-[var(--color-up-soft)] text-[var(--color-up)]"
              }`}
            >
              <div className="flex items-center gap-1.5 font-medium">
                {testResult.ok ? <CheckCircle size={15} /> : <WarningCircle size={15} />}
                <span>{testResult.text}</span>
              </div>
              {testResult.detail && <p className="mt-1 opacity-90">{testResult.detail}</p>}
            </div>
          )}

          {saveMsg && (
            <p
              className={`rounded-lg border px-3.5 py-2 text-xs ${
                saveMsg.ok
                  ? "border-[var(--color-down)]/35 bg-[var(--color-down-soft)] text-[var(--color-down)]"
                  : "border-[var(--color-up)]/35 bg-[var(--color-up-soft)] text-[var(--color-up)]"
              }`}
            >
              {saveMsg.text}
            </p>
          )}

          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--color-line-soft)] pt-3">
            <span className="text-xs text-[var(--color-ink-faint)]">
              {config.updated_at ? `上次更新：${config.updated_at}` : "当前使用环境变量默认配置"}
            </span>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={testing}
                onClick={handleTest}
                className="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-3.5 text-xs font-medium text-[var(--color-ink)] hover:border-[var(--color-accent)]/50 disabled:opacity-50"
              >
                <Lightning size={14} />
                <span>{testing ? "测试中..." : "测试连接"}</span>
              </button>
              <button
                type="submit"
                disabled={saving}
                className="inline-flex min-h-9 items-center gap-1.5 rounded-lg bg-[var(--color-accent)] px-4 text-xs font-medium text-white hover:opacity-95 disabled:opacity-50"
              >
                <FloppyDisk size={14} />
                <span>{saving ? "保存中..." : "保存并热生效"}</span>
              </button>
            </div>
          </div>
        </form>
      </Card>
    </div>
  );
}
