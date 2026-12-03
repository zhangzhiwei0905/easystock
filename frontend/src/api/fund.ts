// 基金板块 API 封装 — 类型与后端 routers/fund.py 的响应结构一一对应。
import { api } from "./client";

export interface FundSearchItem {
  code: string;
  name: string;
  pinyin: string;
  fund_type: string;
  company: string;
  nav: number | null;
  nav_date: string;
}

/** /api/fund/list 行：估值来自 FundValuationLast，GSZ=null 的主动型基金字段可为 null */
export interface FundRow {
  id: number;
  code: string;
  name: string;
  /** 买入金额（元），0 表示仅看涨跌幅 */
  amount: number;
  gsz: number | null;
  gszzl: number | null;
  gztime: string | null;
  nav: number | null;
  pdate: string | null;
  /** 生效涨跌幅：官方估值优先，无估值时为重仓股加权估算 */
  change_pct: number | null;
  estimated: boolean;
  /** 无估值且重仓股缓存未预热：打开详情页即可预热 */
  need_warmup: boolean;
  today_pnl: number | null;
  /** 无估值 QDII（纳指等）的隔夜参考指数；仅展示，不计入收益口径 */
  ref_index: {
    symbol: string;
    name: string;
    change_pct: number;
    quote_time: string;
  } | null;
}

export interface FundSummary {
  /** 官方估值口径的今日收益合计 */
  today_pnl: number;
  /** 重仓股加权估算口径（单独标注，不与官方口径混合） */
  estimated_pnl: number;
  count: number;
  valued_count: number;
  estimate_time: string | null;
}

export interface FundListResp {
  rows: FundRow[];
  summary: FundSummary;
}

export interface FundValuation {
  code: string;
  name: string;
  gsz: number | null;
  gszzl: number | null;
  gztime: string | null;
  nav: number | null;
  pdate: string | null;
}

export interface FundStockHolding {
  code: string;
  name: string;
  /** 占净值比例 %（季报口径） */
  ratio: number | null;
  /** 持股数（万股） */
  shares_wan: number | null;
  /** 持仓市值（万元） */
  mv_wan: number | null;
  price: number | null;
  change_pct: number | null;
  /** 该股对基金净值的拉动（百分点）= 占比% × 涨跌幅% / 100 */
  contribution: number | null;
  /** 东财市场号；0/1 为 A 股，105 等为美股，空为海外无行情 */
  market?: string;
  is_a_share?: boolean;
  /** 是否有可用的实时行情源（海外交易所持仓为 false） */
  quoteable?: boolean;
}

export interface FundHoldingsBlock {
  report_date: string;
  report_label: string;
  stocks: FundStockHolding[];
  /** Σ(占比 × 实时涨跌幅)/100，理解“哪些个股在拉动基金”的核心指标 */
  weighted_change_pct: number | null;
  total_ratio: number;
}

export interface FundAssetAllocation {
  report_date: string;
  stock: number | null;
  bond: number | null;
  cash: number | null;
}

export interface FundNavPoint {
  date: string;
  nav: number | null;
  acc_nav: number | null;
  change_pct: number | null;
}

export interface FundDetailResp {
  code: string;
  name: string;
  valuation: FundValuation | null;
  holdings: FundHoldingsBlock | null;
  asset_allocation: FundAssetAllocation | null;
  nav_history: FundNavPoint[];
}

/** /api/stock/{code}/fund-info：综合分析页给 ETF/LOF 的基金资料。 */
export interface FundInfoResp {
  code: string;
  is_fund: boolean;
  valuation: FundValuation | null;
  holdings: FundHoldingsBlock | null;
  asset_allocation: FundAssetAllocation | null;
  nav_history: FundNavPoint[];
}

export const fundApi = {
  search: (key: string) =>
    api.get<{ results: FundSearchItem[] }>(
      `/api/fund/search?key=${encodeURIComponent(key)}`
    ),
  list: () => api.get<FundListResp>("/api/fund/list"),
  add: (code: string, name: string, amount: number) =>
    api.post<{ ok: boolean; id: number; code: string; name: string }>(
      "/api/fund/list",
      { code, name, amount }
    ),
  updateAmount: (id: number, amount: number) =>
    api.put<{ ok: boolean }>(`/api/fund/list/${id}`, { amount }),
  remove: (id: number) => api.del<{ ok: boolean }>(`/api/fund/list/${id}`),
  detail: (code: string) => api.get<FundDetailResp>(`/api/fund/detail/${code}`),
};
