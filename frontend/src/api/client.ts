import { getAdminToken } from "./admin";

// 后端 API 封装。token 存 localStorage，自动注入持仓接口；管理员同时附带 X-Admin-Token。

const TOKEN_KEY = "astock_token";
export const AUTH_CHANGE_EVENT = "astock-auth-change";
export const ACCOUNT_MERGED_EVENT = "easystock-account-merged";

function notifyAuthChange() {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event(AUTH_CHANGE_EVENT));
  }
}

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}
export function setToken(t: string) {
  localStorage.setItem(TOKEN_KEY, t);
  notifyAuthChange();
}
export function clearToken() {
  localStorage.removeItem(TOKEN_KEY);
  notifyAuthChange();
}

const USER_KEY = "astock_user";
const DISPLAY_NAME_KEY = "astock_display_name";
export function getUsername(): string | null {
  return localStorage.getItem(USER_KEY);
}
export function setUsername(u: string) {
  localStorage.setItem(USER_KEY, u);
}
export function clearUsername() {
  localStorage.removeItem(USER_KEY);
  localStorage.removeItem(DISPLAY_NAME_KEY);
}
export function getDisplayName(): string | null {
  return localStorage.getItem(DISPLAY_NAME_KEY) || getUsername();
}
export function setDisplayName(name: string) {
  localStorage.setItem(DISPLAY_NAME_KEY, name);
  notifyAuthChange();
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init?.headers as Record<string, string>),
  };
  const token = getToken();
  if (token) headers["Authorization"] = `Bearer ${token}`;
  const adminToken = getAdminToken();
  if (adminToken) headers["X-Admin-Token"] = adminToken;
  const res = await fetch(path, { ...init, headers });
  if (res.status === 401) {
    const adminOnly =
      path.startsWith("/api/knowledge/") || path.startsWith("/api/alerts/");
    if (token && !adminOnly) clearToken();
    throw new ApiError("未授权或登录已过期", 401);
  }
  if (!res.ok) {
    let detail = `请求失败 (${res.status})`;
    try {
      const j = await res.json();
      detail = j.detail || detail;
    } catch {
      /* ignore */
    }
    throw new ApiError(detail, res.status);
  }
  return res.json();
}

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

export const api = {
  get: <T>(path: string) => req<T>(path),
  post: <T>(path: string, body?: unknown) =>
    req<T>(path, { method: "POST", body: body ? JSON.stringify(body) : undefined }),
  put: <T>(path: string, body?: unknown) =>
    req<T>(path, { method: "PUT", body: body ? JSON.stringify(body) : undefined }),
  patch: <T>(path: string, body?: unknown) =>
    req<T>(path, { method: "PATCH", body: body ? JSON.stringify(body) : undefined }),
  del: <T>(path: string) => req<T>(path, { method: "DELETE" }),
};

export interface AuthResp {
  ok: boolean;
  token: string;
  username: string;
  display_name?: string;
  is_new_user?: boolean;
}

export interface AuthProviders {
  password: boolean;
  sms: boolean;
  email: boolean;
  linuxdo: boolean;
  registration_enabled: boolean;
}

export interface UserProfile {
  id: number;
  username: string;
  display_name: string;
  avatar_url: string;
  has_phone: boolean;
  phone_masked: string;
  has_email: boolean;
  email_masked: string;
  has_linuxdo: boolean;
  linuxdo_username?: string;
  has_password: boolean;
  is_admin?: boolean;
}

export interface OtpSendResp {
  ok: boolean;
  registered: boolean;
  dev_code?: string;
}

export const authApi = {
  providers: () => api.get<AuthProviders>("/api/auth/providers"),
  register: (username: string, password: string) =>
    api.post<AuthResp>("/api/auth/register", { username, password }),
  login: (username: string, password: string) =>
    api.post<AuthResp>("/api/auth/login", { username, password }),
  me: () => api.get<UserProfile>("/api/auth/me"),
  updateProfile: (display_name: string) =>
    api.patch<{ ok: boolean; display_name: string; profile: UserProfile }>("/api/auth/profile", {
      display_name,
    }),
  setPassword: (new_password: string, old_password?: string) =>
    api.post<{ ok: boolean; profile: UserProfile }>("/api/auth/password", {
      new_password,
      old_password,
    }),
  smsSend: (phone: string, purpose: "login" | "bind" = "login") =>
    api.post<OtpSendResp>("/api/auth/sms/send", { phone, purpose }),
  smsLogin: (phone: string, code: string) =>
    api.post<AuthResp>("/api/auth/sms/login", { phone, code }),
  bindPhone: (phone: string, code: string) =>
    api.post<{ ok: boolean; merged?: boolean; profile: UserProfile }>("/api/auth/bind/phone", { phone, code }),
  emailSend: (email: string, purpose: "login" | "bind" = "login") =>
    api.post<OtpSendResp>("/api/auth/email/send", { email, purpose }),
  emailLogin: (email: string, code: string) =>
    api.post<AuthResp>("/api/auth/email/login", { email, code }),
  bindEmail: (email: string, code: string) =>
    api.post<{ ok: boolean; merged?: boolean; profile: UserProfile }>("/api/auth/bind/email", { email, code }),
  oauthExchange: (ticket: string) =>
    api.post<AuthResp>("/api/auth/oauth/exchange", { ticket }),
  logout: () => api.post<{ ok: boolean }>("/api/auth/logout"),
};

// ── 类型 ──────────────────────────────────────────────────────────
export interface Quote {
  name: string;
  price: number;
  last_close: number;
  open: number;
  change_amt: number;
  change_pct: number;
  high: number;
  low: number;
  amount_wan: number;
  turnover_pct: number;
  pe_ttm: number;
  amplitude_pct: number;
  mcap_yi: number;
  float_mcap_yi: number;
  pb: number;
  limit_up: number;
  limit_down: number;
  vol_ratio: number;
  pe_static: number;
  /** 腾讯证券类型：GP-A / ETF / LOF / QDII-ETF 等 */
  instrument_type?: string;
  /** 场内基金专属：IOPV 参考净值、溢折价率(%)、最新单位净值 */
  iopv?: number;
  premium_pct?: number;
  nav?: number;
}

export interface HoldingRow {
  id: number;
  code: string;
  name: string;
  price: number;
  last_close: number;
  change_pct: number;
  cost: number;
  shares: number;
  today_buy_shares: number;
  sellable_shares: number;
  locked_shares: number;
  t1_locked: boolean;
  market_value: number;
  cost_value: number;
  pnl: number;
  pnl_pct: number;
  today_pnl: number;
  trade_count?: number;
  realized_pnl?: number;
  last_trade_date?: string;
  last_trade_side?: TradeSide | "";
}

export interface PortfolioSummary {
  market_value: number;
  cost_value: number;
  pnl: number;
  pnl_pct: number;
  today_pnl: number;
  today_pnl_pct: number;
  realized_pnl?: number;
}

export type TradeSide = "buy" | "sell";

export interface PortfolioTrade {
  id: number;
  holding_id: number | null;
  code: string;
  name: string;
  side: TradeSide;
  price: number;
  shares: number;
  trade_date: string;
  note: string;
  cost_before: number;
  shares_before: number;
  cost_after: number;
  shares_after: number;
  realized_pnl: number;
  created_at: string;
}

export interface KLineData {
  keys: string[];
  rows: Record<string, string>[];
}

export interface StockQuoteResponse {
  code: string;
  quote: Partial<Quote>;
}

export interface StockKLineResponse {
  code: string;
  kline: KLineData;
}

export interface StockProfile {
  industry?: string;
  total_shares?: number;
  float_shares?: number;
  list_date?: string;
}

export interface StockProfileResponse {
  code: string;
  info: StockProfile;
}

// ── 资金面渐进子端点（龙虎榜/两融/大宗/股东/分红/解禁） ─────────────
export interface DragonTigerRecord {
  date: string;
  reason: string;
  net_buy: number;
  turnover?: number;
}

export interface DragonTigerSeat {
  name: string;
  buy_amt: number;
  sell_amt: number;
  net: number;
}

export interface DragonTigerData {
  records: DragonTigerRecord[];
  seats?: { buy: DragonTigerSeat[]; sell: DragonTigerSeat[] };
  institution?: { buy_amt: number; sell_amt: number; net_amt: number };
}

export interface MarginRow {
  date: string;
  rzye: number;
  rqye: number;
}

export interface BlockTradeRow {
  date: string;
  price: number;
  premium_pct: number;
  buyer: string;
}

export interface HolderRow {
  date: string;
  holder_num: number;
  change_ratio: number;
}

export interface DividendRow {
  date: string;
  bonus_rmb: number;
  transfer_ratio: number;
  bonus_ratio: number;
}

export interface LockupBatch {
  date: string;
  type: string;
  ratio: number;
}

export interface LockupData {
  history: LockupBatch[];
  upcoming: LockupBatch[];
}


// ── 涨停连板天梯 ──────────────────────────────────────────────────
export interface IndexQuote {
  code: string;
  name: string;
  price: number;
  last_close: number;
  change_amt: number;
  change_pct: number;
}

export interface LadderStock {
  code: string;
  name: string;
  industry: string;
  price: number;
  change_pct: number;
  turnover_pct: number;
  amount_yi: number;
  seal_fund_yi: number;
  /** 最后封板时间 HH:MM */
  seal_time: string;
  first_seal_time: string;
  broken_times: number;
  broken: boolean;
  /** 竞价封板且全天未炸 */
  is_yizi: boolean;
  boards: number;
}

export interface LadderTier {
  boards: number;
  label: string;
  count: number;
  stocks: LadderStock[];
}

export interface LadderIndustry {
  name: string;
  count: number;
}

export interface LadderStats {
  limit_up: number;
  consecutive: number;
  broken: number;
  limit_down: number;
  seal_rate: number | null;
}

export interface LimitUpLadder {
  trade_date: string;
  weekday: string;
  is_today: boolean;
  index: IndexQuote | null;
  stats: LadderStats;
  industries: LadderIndustry[];
  tiers: LadderTier[];
}

export interface PortfolioReview {
  code: string;
  kline: KLineData;
  trades: PortfolioTrade[];
}
