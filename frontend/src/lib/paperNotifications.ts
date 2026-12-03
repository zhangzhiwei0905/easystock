import { createContext, useContext } from "react";

export type PaperAction = "open" | "add" | "reduce" | "sell";

export interface PaperTradeItem {
  id: number;
  trade_date: string;
  ts: string;
  code: string;
  name: string;
  action: PaperAction;
  action_label: string;
  reason_code: string;
  reason: string;
  trigger_price: number;
  fill_price: number;
  shares: number;
  amount: number;
  fee: number;
  cash_after: number;
  position_after: number;
  avg_cost_after: number;
  realized_pnl: number;
}

export interface PaperNotificationsResp {
  date: string;
  last_seen_trade_id: number;
  latest_trade_id: number;
  unread_count: number;
  unread_trades: PaperTradeItem[];
  today_count: number;
  today_trades: PaperTradeItem[];
}

export interface PaperNotificationContextValue {
  authed: boolean;
  date: string;
  lastSeenTradeId: number;
  latestTradeId: number;
  unreadCount: number;
  unreadTrades: PaperTradeItem[];
  todayCount: number;
  todayTrades: PaperTradeItem[];
  acking: boolean;
  refresh: () => Promise<void>;
  ack: (upToId?: number) => Promise<void>;
}

export interface PaperActionMeta {
  label: string;
  tone: "up" | "down" | "gold";
  badgeClass: string;
}

export function paperActionMeta(action: PaperAction, reasonCode?: string): PaperActionMeta {
  if (reasonCode === "take_profit") {
    return {
      label: "20%止盈",
      tone: "gold",
      badgeClass: "border-[var(--color-gold)]/40 bg-[var(--color-gold-soft)] text-[var(--color-gold)]",
    };
  }
  if (reasonCode === "breakeven_stop") {
    return {
      label: "保本卖出",
      tone: "gold",
      badgeClass: "border-[var(--color-gold)]/40 bg-[var(--color-gold-soft)] text-[var(--color-gold)]",
    };
  }
  if (reasonCode === "stop_break") {
    return {
      label: "止损卖出",
      tone: "down",
      badgeClass: "border-[var(--color-down)]/35 bg-[var(--color-down-soft)] text-[var(--color-down)]",
    };
  }
  if (reasonCode === "reduce_break") {
    return {
      label: "破线减仓",
      tone: "down",
      badgeClass: "border-[var(--color-down)]/35 bg-[var(--color-down-soft)] text-[var(--color-down)]",
    };
  }
  if (action === "open") {
    return {
      label: "建仓",
      tone: "up",
      badgeClass: "border-[var(--color-up)]/35 bg-[var(--color-up-soft)] text-[var(--color-up)]",
    };
  }
  if (action === "add") {
    return {
      label: "加仓",
      tone: "up",
      badgeClass: "border-[var(--color-up)]/35 bg-[var(--color-up-soft)] text-[var(--color-up)]",
    };
  }
  if (action === "reduce") {
    return {
      label: "减仓",
      tone: "down",
      badgeClass: "border-[var(--color-down)]/35 bg-[var(--color-down-soft)] text-[var(--color-down)]",
    };
  }
  return {
    label: "卖出",
    tone: "down",
    badgeClass: "border-[var(--color-down)]/35 bg-[var(--color-down-soft)] text-[var(--color-down)]",
  };
}

export function formatPaperTime(ts: string, todayDate?: string): string {
  const date = ts.slice(0, 10);
  const time = ts.slice(11, 16);
  if (todayDate && date === todayDate && time) {
    return time;
  }
  return time ? `${date.slice(5)} ${time}` : date;
}

export function mergeGuidanceTrades(
  todayTrades: PaperTradeItem[],
  unreadTrades: PaperTradeItem[],
): PaperTradeItem[] {
  const byId = new Map<number, PaperTradeItem>();
  for (const item of todayTrades) {
    byId.set(item.id, item);
  }
  for (const item of unreadTrades) {
    if (!byId.has(item.id)) {
      byId.set(item.id, item);
    }
  }
  return [...byId.values()].sort((a, b) => b.id - a.id);
}

const DEFAULT_VALUE: PaperNotificationContextValue = {
  authed: false,
  date: "",
  lastSeenTradeId: 0,
  latestTradeId: 0,
  unreadCount: 0,
  unreadTrades: [],
  todayCount: 0,
  todayTrades: [],
  acking: false,
  refresh: async () => {},
  ack: async () => {},
};

export const PaperNotificationContext = createContext<PaperNotificationContextValue>(DEFAULT_VALUE);

export function usePaperNotifications(): PaperNotificationContextValue {
  return useContext(PaperNotificationContext);
}
