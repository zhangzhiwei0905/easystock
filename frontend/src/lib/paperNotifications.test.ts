import assert from "node:assert/strict";
import test from "node:test";
import {
  formatPaperTime,
  mergeGuidanceTrades,
  paperActionMeta,
  type PaperTradeItem,
} from "./paperNotifications.ts";

function makeTrade(overrides: Partial<PaperTradeItem>): PaperTradeItem {
  return {
    id: 1,
    trade_date: "2026-12-01",
    ts: "2026-12-01T10:15:00+08:00",
    code: "000001",
    name: "平安银行",
    action: "open",
    action_label: "建仓",
    reason_code: "entry_s1",
    reason: "回踩第一买点 10.00，按目标价模拟成交",
    trigger_price: 10.02,
    fill_price: 10.0,
    shares: 2000,
    amount: 20000,
    fee: 5,
    cash_after: 79995,
    position_after: 2000,
    avg_cost_after: 10.0025,
    realized_pnl: 0,
    ...overrides,
  };
}

test("paperActionMeta covers all action and reasonCode branches", () => {
  assert.equal(paperActionMeta("sell", "take_profit").label, "20%止盈");
  assert.equal(paperActionMeta("sell", "take_profit").tone, "gold");
  assert.equal(paperActionMeta("sell", "breakeven_stop").label, "保本卖出");
  assert.equal(paperActionMeta("sell", "breakeven_stop").tone, "gold");
  assert.equal(paperActionMeta("sell", "stop_break").label, "止损卖出");
  assert.equal(paperActionMeta("sell", "stop_break").tone, "down");
  assert.equal(paperActionMeta("reduce", "reduce_break").label, "破线减仓");
  assert.equal(paperActionMeta("reduce", "reduce_break").tone, "down");
  assert.equal(paperActionMeta("open", "entry_s1").label, "建仓");
  assert.equal(paperActionMeta("open", "entry_s1").tone, "up");
  assert.equal(paperActionMeta("add", "entry_zone").label, "加仓");
  assert.equal(paperActionMeta("add", "entry_zone").tone, "up");
  assert.equal(paperActionMeta("reduce").label, "减仓");
  assert.equal(paperActionMeta("sell").label, "卖出");
});

test("formatPaperTime omits date on same day and keeps MM-DD cross-day", () => {
  assert.equal(formatPaperTime("2026-12-01T10:15:00+08:00", "2026-12-01"), "10:15");
  assert.equal(formatPaperTime("2026-11-30T14:35:00+08:00", "2026-12-01"), "11-30 14:35");
  assert.equal(formatPaperTime("2026-11-30"), "2026-11-30");
});

test("mergeGuidanceTrades deduplicates and sorts descending by id", () => {
  const t1 = makeTrade({ id: 1, trade_date: "2026-11-30", ts: "2026-11-30T14:00:00+08:00" });
  const t2 = makeTrade({ id: 2, trade_date: "2026-12-01", ts: "2026-12-01T09:45:00+08:00" });
  const t3 = makeTrade({ id: 3, trade_date: "2026-12-01", ts: "2026-12-01T10:30:00+08:00" });

  const merged = mergeGuidanceTrades([t2, t3], [t1, t3]);
  assert.deepEqual(
    merged.map((t) => t.id),
    [3, 2, 1],
  );
});
