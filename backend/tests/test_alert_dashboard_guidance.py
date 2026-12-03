"""Daily operation guidance stays current after a sell reminder was fired."""
from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from services import alert_dashboard, alerts, auth, db, portfolio

DAY = "2026-11-11"
SH = ZoneInfo("Asia/Shanghai")


def _event(kind: str, *, confirmed: int = 1) -> dict:
    return {
        "id": 1,
        "rule_id": 11,
        "user_id": 1,
        "code": "600036",
        "name": "招商银行",
        "trade_date": DAY,
        "line": "s2",
        "direction": "break_below",
        "price_level": 9.5,
        "fired_price": 9.4,
        "fired_at": f"{DAY}T10:00:00+08:00",
        "context_json": json.dumps({"action_kind": kind, "role": "holding"}),
        "delivered": 1,
        "confirmed": confirmed,
    }


def _plan(*, category: str, position: dict | None = None) -> dict:
    plan = {
        "code": "600036",
        "name": "招商银行",
        "role": "holding",
        "category": category,
        "reason": "实时分类原因",
        "next_action": "实时动作",
        "confirm_bars": 2,
        "confirmed_bars": 1,
        "rule_ids": [11],
    }
    if position is not None:
        plan["position"] = position
    return plan


def test_holding_sell_reminder_does_not_freeze_daily_guidance():
    still_broken = alert_dashboard._daily_guidance(
        _plan(category="sell"), [_event("sell")])
    recovered_to_trend = alert_dashboard._daily_guidance(
        _plan(category="reduce"), [_event("sell")])
    recovered_above_trend = alert_dashboard._daily_guidance(
        _plan(category="hold"), [_event("sell")])

    assert still_broken["action"] == "sell"
    assert "持仓仍在" in still_broken["headline"]
    assert recovered_to_trend["action"] == "reduce"
    assert "反抽" in recovered_to_trend["headline"]
    assert recovered_above_trend["action"] == "hold"
    assert "风险暂缓" in recovered_above_trend["headline"]


def test_dashboard_guidance_includes_actual_position(monkeypatch):
    portfolio.init_db()
    auth.ensure_user_id_columns()
    with db.get_conn() as conn:
        conn.execute(
            """INSERT INTO holdings (
                   user_id, code, name, cost, shares,
                   pnl_start_date, pnl_start_shares, pnl_start_cash)
               VALUES (1, '600036', '招商银行', 10.0, 200, ?, 200, 2000)""",
            (DAY,),
        )

    def kline(_code: str, **_):
        return {
            "rows": [
                {"time": f"2026-11-0{index + 1}", "open": "10.0",
                 "low": "9.5", "high": "10.2", "close": "9.8"}
                for index in range(5)
            ],
        }

    alerts.sync_holding_rules(DAY, user_id=1, kline_fn=kline)
    result = alert_dashboard.build_dashboard(
        DAY,
        1,
        quotes={
            "600036": {
                "name": "招商银行",
                "price": 9.4,
                "change_pct": -3.0,
                "quote_time": "20261111101500",
            },
        },
        now=datetime.fromisoformat(f"{DAY}T10:15:00").replace(tzinfo=SH),
    )

    stock = result["stocks"][0]
    assert stock["position"] == {
        "shares": 200.0,
        "avg_cost": 10.0,
        "market_value": 1880.0,
        "today_buy_shares": 200.0,
        "sellable_shares": 0.0,
        "locked_shares": 200.0,
        "t1_locked": True,
    }
    assert stock["guidance"]["action"] == "sell"
    assert stock["guidance"]["headline"] == "今日新买，T+1 锁定"
    assert stock["guidance"]["can_sell"] is False
    assert stock["guidance"]["next_step"]


def test_partial_t1_lock_tells_exact_sellable_quantity():
    plan = _plan(category="sell", position={
        "shares": 300,
        "sellable_shares": 100,
        "locked_shares": 200,
        "t1_locked": True,
    })
    guidance = alert_dashboard._daily_guidance(plan, [])

    assert guidance["action"] == "sell"
    assert "今日可卖 100 股" in guidance["headline"]
    assert "200" in guidance["reason"]
    assert "今日最多卖出 100 股" in guidance["next_step"]
    assert guidance["can_sell"] is True
