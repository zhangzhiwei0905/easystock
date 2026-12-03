import { ApiError, getToken } from "./client";

const ADMIN_TOKEN_KEY = "astock_admin_token";
export const ADMIN_AUTH_CHANGE_EVENT = "astock-admin-auth-change";

function notifyAdminAuthChange() {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event(ADMIN_AUTH_CHANGE_EVENT));
  }
}

export function getAdminToken(): string | null {
  return localStorage.getItem(ADMIN_TOKEN_KEY);
}

/** 获取有效管理员凭据：优先独立后台 token，否则复用已授权的前台账号 token。 */
export function getEffectiveAdminToken(): string | null {
  return getAdminToken() || getToken();
}

export function setAdminToken(token: string) {
  localStorage.setItem(ADMIN_TOKEN_KEY, token);
  notifyAdminAuthChange();
}

export function clearAdminToken() {
  localStorage.removeItem(ADMIN_TOKEN_KEY);
  notifyAdminAuthChange();
}

async function adminReq<T>(path: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init?.headers as Record<string, string>),
  };
  const token = getEffectiveAdminToken();
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(path, { ...init, headers });
  if (res.status === 401) {
    if (getAdminToken()) clearAdminToken();
    throw new ApiError("管理员未登录或会话已过期", 401);
  }
  if (!res.ok) {
    let detail = `请求失败 (${res.status})`;
    try {
      const data = await res.json();
      detail = data.detail || detail;
    } catch {
      /* 忽略非JSON响应 */
    }
    throw new ApiError(detail, res.status);
  }
  return res.json();
}

export interface AdminOverview {
  total_users: number;
  active_today_users: number;
  online_users: number;
  today_active_seconds: number;
  total_active_seconds: number;
  ai_calls_today: number;
  ai_calls_total: number;
  ai_tokens_today: number;
  ai_tokens_total: number;
  registration_enabled: boolean;
  llm_provider: string;
  llm_model: string;
  has_api_key: boolean;
}

export interface AdminUserRow {
  id: number;
  username: string;
  display_name?: string;
  has_phone?: boolean;
  phone_masked?: string;
  has_email?: boolean;
  email_masked?: string;
  has_linuxdo?: boolean;
  linuxdo_username?: string;
  is_admin?: boolean;
  created_at: string;
  online: boolean;
  last_active_at: string;
  last_path: string;
  today_seconds: number;
  week_seconds: number;
  total_seconds: number;
  active_days: number;
  holdings_count: number;
  fund_count: number;
  trade_count: number;
  watchlist_count: number;
  ai_calls_total: number;
  ai_calls_today: number;
  ai_tokens_total: number;
  last_ai_at: string;
}

export interface AdminAiLogItem {
  id: number;
  user_id: number | null;
  username: string;
  scene: string;
  scene_label: string;
  model: string;
  request_summary: string;
  request_content: string;
  response_preview: string;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  latency_ms: number;
  ok: boolean;
  error: string;
  created_at: string;
}

export interface AdminUserStockHolding {
  id: number;
  code: string;
  name: string;
  cost: number;
  shares: number;
  price: number;
  change_pct: number;
  market_value: number;
  cost_value: number;
  pnl: number;
  pnl_pct: number;
  today_pnl: number;
  trade_count: number;
  updated_at: string;
}

export interface AdminUserFundHolding {
  id: number;
  code: string;
  name: string;
  amount: number;
  gszzl: number | null;
  gztime: string | null;
  today_pnl: number | null;
  updated_at: string;
}

export interface AdminUserTrade {
  id: number;
  code: string;
  name: string;
  side: "buy" | "sell";
  price: number;
  shares: number;
  trade_date: string;
  note: string;
  realized_pnl: number;
  fee: number;
}

export interface AdminUserGroup {
  id: number;
  name: string;
  is_reserved: boolean;
  stocks: { code: string; name: string }[];
}

export interface AdminUserDetail {
  user: AdminUserRow;
  daily_activity: {
    date: string;
    seconds: number;
    heartbeats: number;
    last_active_at: string;
    last_path: string;
  }[];
  stock_holdings: {
    rows: AdminUserStockHolding[];
    summary: {
      market_value: number;
      cost_value: number;
      pnl: number;
      pnl_pct: number;
      today_pnl: number;
    };
  };
  fund_holdings: AdminUserFundHolding[];
  trades: AdminUserTrade[];
  groups: AdminUserGroup[];
  ai_logs: AdminAiLogItem[];
  ai_logs_total: number;
}

export interface LlmPreset {
  id: string;
  name: string;
  base_url: string;
  default_model: string;
  hint: string;
}

export interface LlmPublicConfig {
  provider_name: string;
  base_url: string;
  api_key_masked: string;
  has_api_key: boolean;
  api_key_source: "db" | "env" | "none";
  model: string;
  timeout_seconds: number;
  default_temperature: number | null;
  updated_at: string;
  presets: LlmPreset[];
}

export interface PromptItem {
  scene: string;
  label: string;
  group: "content" | "structured";
  description: string;
  warning: string;
  system_prompt: string;
  default_prompt: string;
  is_custom: boolean;
  updated_at: string;
}

export interface AdminBarkUserOption {
  id: number;
  username: string;
  holdings_count: number;
  group_stock_count: number;
}

export interface AdminBarkChannel {
  server_url: string;
  has_bark_key: boolean;
  bark_key_masked: string;
  key_source: "db" | "env" | "none";
  app_base_url: string;
  owner_user_id: number | null;
  alerts_push_enabled: boolean;
  users: AdminBarkUserOption[];
}

export interface AdminBarkNewsPush {
  enabled: boolean;
  scope: "holdings" | "holdings_and_watchlist" | "all_tracked";
  important_only: boolean;
  daily_cap: number;
  sound: string;
  pushed_today: number;
}

export interface AdminBarkAlertPush {
  segments: {
    change_pct: boolean;
    next_line: boolean;
    vol_ratio: boolean;
    seq_of_day: boolean;
    limit_flag: boolean;
    note: boolean;
  };
  title_style: string;
  sound_break: string;
  sound_touch: string;
  push_cooldown: number;
  push_daily_cap: number;
  min_severity: string;
}

export interface AdminBarkRecentEvent {
  id: string;
  kind: "news" | "alert";
  code: string;
  name: string;
  title: string;
  detail: string;
  delivered: boolean;
  created_at: string;
}

export interface AdminBarkConfigResp {
  ok?: boolean;
  channel: AdminBarkChannel;
  news_push: AdminBarkNewsPush;
  alert_push: AdminBarkAlertPush;
  sounds: string[];
  recent_events: AdminBarkRecentEvent[];
}

export const adminApi = {
  login: (password: string) =>
    adminReq<{ ok: boolean; token: string }>("/api/admin/login", {
      method: "POST",
      body: JSON.stringify({ password }),
    }),
  me: () => adminReq<{ ok: boolean; password_source: string }>("/api/admin/me"),
  logout: () => adminReq<{ ok: boolean }>("/api/admin/logout", { method: "POST" }),
  overview: () => adminReq<AdminOverview>("/api/admin/overview"),
  users: (q = "", sort = "last_active") => {
    const qs = new URLSearchParams();
    if (q.trim()) qs.set("q", q.trim());
    if (sort) qs.set("sort", sort);
    return adminReq<{ users: AdminUserRow[] }>(`/api/admin/users?${qs.toString()}`);
  },
  userDetail: (userId: number) =>
    adminReq<AdminUserDetail>(`/api/admin/users/${userId}/detail`),
  getLlmConfig: () => adminReq<LlmPublicConfig>("/api/admin/llm/config"),
  saveLlmConfig: (payload: {
    provider_name?: string;
    base_url?: string;
    api_key?: string;
    clear_api_key?: boolean;
    model?: string;
    timeout_seconds?: number;
    default_temperature?: number | null;
  }) =>
    adminReq<{ ok: boolean; config: LlmPublicConfig }>("/api/admin/llm/config", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  fetchLlmModels: (payload: { base_url?: string; api_key?: string }) =>
    adminReq<{
      ok: boolean;
      models: { id: string; owned_by: string }[];
      endpoint?: string;
      error?: string;
    }>("/api/admin/llm/models", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  testLlm: (payload: { base_url?: string; api_key?: string; model?: string }) =>
    adminReq<{
      ok: boolean;
      latency_ms: number;
      model?: string;
      reply?: string;
      error?: string;
    }>("/api/admin/llm/test", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getLlmLogs: (params?: { user_id?: number; scene?: string; limit?: number; offset?: number }) => {
    const qs = new URLSearchParams();
    if (params?.user_id != null) qs.set("user_id", String(params.user_id));
    if (params?.scene) qs.set("scene", params.scene);
    if (params?.limit != null) qs.set("limit", String(params.limit));
    if (params?.offset != null) qs.set("offset", String(params.offset));
    return adminReq<{ items: AdminAiLogItem[]; total: number }>(
      `/api/admin/llm/logs?${qs.toString()}`
    );
  },
  getPrompts: () => adminReq<{ prompts: PromptItem[] }>("/api/admin/prompts"),
  savePrompt: (scene: string, system_prompt: string) =>
    adminReq<{ ok: boolean; prompt: PromptItem }>(`/api/admin/prompts/${scene}`, {
      method: "PUT",
      body: JSON.stringify({ system_prompt }),
    }),
  resetPrompt: (scene: string) =>
    adminReq<{ ok: boolean; prompt: PromptItem }>(`/api/admin/prompts/${scene}/reset`, {
      method: "POST",
    }),
  getSecurity: () =>
    adminReq<{ registration_enabled: boolean; password_source: string }>("/api/admin/security"),
  setRegistration: (enabled: boolean) =>
    adminReq<{ ok: boolean; registration_enabled: boolean }>("/api/admin/security/registration", {
      method: "PUT",
      body: JSON.stringify({ enabled }),
    }),
  changePassword: (old_password: string, new_password: string) =>
    adminReq<{ ok: boolean }>("/api/admin/security/password", {
      method: "POST",
      body: JSON.stringify({ old_password, new_password }),
    }),
  logoutAll: () =>
    adminReq<{ ok: boolean }>("/api/admin/security/logout-all", { method: "POST" }),
  getBarkConfig: () => adminReq<AdminBarkConfigResp>("/api/admin/bark/config"),
  saveBarkConfig: (payload: {
    channel?: Record<string, unknown>;
    news_push?: Record<string, unknown>;
    alert_push?: Record<string, unknown>;
  }) =>
    adminReq<AdminBarkConfigResp>("/api/admin/bark/config", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  testBark: (payload?: {
    bark_key?: string;
    server_url?: string;
    kind?: "general" | "news" | "alert";
    sound?: string;
  }) =>
    adminReq<{ ok: boolean; message: string }>("/api/admin/bark/test", {
      method: "POST",
      body: JSON.stringify(payload ?? {}),
    }),
};
