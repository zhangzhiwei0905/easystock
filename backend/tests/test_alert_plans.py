"""股票级盯盘计划：动态分类、持仓优先和计划成员去重。"""
from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from services import alerts, auth, db, portfolio

DAY = "2026-11-11"
SH = ZoneInfo("Asia/Shanghai")
NOW = datetime.fromisoformat(f"{DAY}T10:15:00").replace(tzinfo=SH)


def _quote(price: float, *, name="测试股票", open_=None, last_close=None,
           change_pct=0.0) -> dict:
    return {
        "name": name,
        "price": price,
        "open": open_,
        "last_close": last_close,
        "change_pct": change_pct,
        "quote_time": f"{DAY.replace('-', '')}101500",
    }


def _add_holding(user_id: int, code: str, name: str, shares: float = 100) -> None:
    portfolio.init_db()
    auth.ensure_user_id_columns()
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO holdings (user_id, code, name, cost, shares) VALUES (?,?,?,?,?)",
            (user_id, code, name, 10.0, shares),
        )


def _add_source(user_id: int, code: str, name: str, source: str, levels: dict,
                *, invalid_reason: str | None = None, gap_pct: float | None = None) -> None:
    alerts.init_db()
    with db.get_conn() as conn:
        conn.execute(
            """INSERT INTO alert_plan_sources (
                   user_id, trade_date, code, name, source, gap_pct,
                   levels_json, invalid_reason, created_at)
               VALUES (?,?,?,?,?,?,?,?,datetime('now'))""",
            (user_id, DAY, code, name, source, gap_pct,
             json.dumps(levels, ensure_ascii=False), invalid_reason),
        )


def _add_rule(user_id: int, code: str, name: str, source: str, line: str,
              direction: str, level: float, *, status: str = "armed",
              notify: int = 1, confirm_bars: int = 1,
              confirmed_bars: int = 0) -> int:
    alerts.init_db()
    with db.get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO alert_rules (
                   user_id, code, name, source, line, direction, price_level,
                   tolerance, confirm, notify, confirm_bars, confirmed_bars,
                   trade_date, status, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,datetime('now'))""",
            (user_id, code, name, source, line, direction, level, 0.0025,
             "minute" if direction != "break_below" else "tick", notify,
             confirm_bars, confirmed_bars, DAY, status),
        )
        return int(cur.lastrowid)


def test_holding_classification_prioritizes_sell_and_reduce():
    levels = {"s1": 10.0, "s2": 9.5, "ma5": 9.8}

    sell = alerts.classify_stock_plan(
        "holding", levels, _quote(9.4), NOW)
    reduce = alerts.classify_stock_plan(
        "holding", levels, _quote(9.7), NOW)
    add = alerts.classify_stock_plan(
        "holding", levels, _quote(9.98), NOW)
    hold = alerts.classify_stock_plan(
        "holding", levels, _quote(10.3), NOW)
    pending = alerts.classify_stock_plan(
        "holding", levels, None, NOW)

    assert [sell["category"], reduce["category"], add["category"], hold["category"]] == [
        "sell", "reduce", "add", "hold",
    ]
    assert pending["category"] == "data_pending"
    assert "没" not in add["next_action"] and "考虑加仓" in add["next_action"]


def test_journal_classification_uses_quote_and_confirmation_progress():
    levels = {"s1": 10.0, "s2": 9.5, "buy_lo": 10.0,
              "buy_hi": 10.5, "gap_limit": 4.0}
    watching = [{
        "line": "s1", "direction": "touch", "status": "watching",
        "tolerance": 0.0025, "confirm_bars": 2,
        "confirmed_bars": 1, "watching_at": f"{DAY}T10:14:00+08:00",
    }]

    pending = alerts.classify_stock_plan(
        "journal", levels, _quote(10.0), NOW, watching)
    fired = alerts.classify_stock_plan(
        "journal", levels, _quote(10.0), NOW,
        [{"line": "s1", "direction": "touch", "status": "fired",
          "tolerance": 0.0025, "confirm_bars": 2}])
    avoid_gap = alerts.classify_stock_plan(
        "journal", levels,
        _quote(11.0, open_=10.6, last_close=10.0, change_pct=10.0), NOW)
    avoid_break = alerts.classify_stock_plan(
        "journal", levels, _quote(9.4), NOW)
    no_levels = alerts.classify_stock_plan(
        "journal", {}, _quote(10.0), NOW)

    assert pending["category"] == "pending_buy"
    assert "1/2" in pending["reason"]
    assert fired["category"] == "buy_signal"
    assert "已确认" in fired["reason"]
    assert avoid_gap["category"] == "avoid" and "冲高不追" in avoid_gap["next_action"]
    assert avoid_break["category"] == "avoid"
    assert no_levels["category"] == "data_pending"


# 11-20 日报冰山冷热线位：MA5 高于 S1，买入区间整体在 S1 上方。
BINGSHAN = {"s1": 10.71, "s2": 10.71, "buy_lo": 11.53, "buy_hi": 12.06}
S1_ARMED = {"line": "s1", "direction": "touch", "status": "armed",
            "tolerance": 0.0025, "confirm_bars": 2}


def _zone_lower(status: str, *, confirmed_bars: int = 0) -> dict:
    return {"line": "buy_zone", "direction": "touch", "status": status,
            "tolerance": 0.0025, "confirm_bars": 2,
            "confirmed_bars": confirmed_bars}


def test_zone_lower_touch_drives_pending_buy_and_confirmed_buy():
    """区间下沿高于 S1 时，贴近下沿即入带，状态由下沿规则的 watching/fired 决定。"""
    pending = alerts.classify_stock_plan(
        "journal", BINGSHAN, _quote(11.54), NOW,
        [S1_ARMED, _zone_lower("watching", confirmed_bars=1)])
    confirmed = alerts.classify_stock_plan(
        "journal", BINGSHAN, _quote(11.55), NOW,
        [S1_ARMED, _zone_lower("fired")])
    # 区间中段、离下沿和 S1 都远：仍只是等待，但要说清「在区间内、未到下沿」
    inside = alerts.classify_stock_plan(
        "journal", BINGSHAN, _quote(11.80), NOW,
        [S1_ARMED, _zone_lower("armed")])

    assert pending["category"] == "pending_buy"
    assert "1/2" in pending["reason"]
    assert confirmed["category"] == "buy_signal"
    assert inside["category"] == "wait"
    assert inside["reason"] == "现价在买入区间内，还没到区间下沿"
    assert alerts.classify_stock_plan(
        "journal", BINGSHAN, _quote(12.50), NOW, [S1_ARMED]
    )["reason"] == "现价还在买点上方"


def test_silent_rule_fired_never_confirms_a_buy_point():
    """静默规则（MA5、区间上沿）fired 不得让页面显示已到买点或已提醒。"""
    levels = {"s1": 10.0, "s2": 9.5, "ma5": 9.8,
              "buy_lo": 10.0, "buy_hi": 10.5}
    silent_fired = [
        {"line": "ma5", "direction": "break_below", "status": "fired",
         "tolerance": 0.0025, "confirm_bars": 1},
        {"line": "buy_zone", "direction": "cross_above", "status": "fired",
         "tolerance": 0.0025, "confirm_bars": 1},
    ]

    at_s1 = alerts.classify_stock_plan(
        "journal", levels, _quote(10.0), NOW, [S1_ARMED, *silent_fired])
    away = alerts.classify_stock_plan(
        "journal", levels, _quote(10.6), NOW, [S1_ARMED, *silent_fired])

    assert at_s1["category"] == "pending_buy"
    assert away["category"] == "wait" and "已提醒" not in away["reason"]


def test_equal_buy_and_stop_is_one_line_not_a_duplicate_buy_point():
    """中京电子式重合线：12.48 既是买点价也是最后一道线，只说一条线。"""
    levels = {"s1": 12.48, "s2": 12.48, "buy_lo": 12.48, "buy_hi": 13.11}
    statuses = [
        {"line": "s1", "direction": "touch", "status": "armed",
         "tolerance": 0.0025, "confirm_bars": 2},
        {"line": "buy_zone", "direction": "touch", "status": "armed",
         "tolerance": 0.0025, "confirm_bars": 2},
    ]

    at_line = alerts.classify_stock_plan(
        "journal", levels, _quote(12.48), NOW, statuses)
    below = alerts.classify_stock_plan(
        "journal", levels, _quote(12.40), NOW, statuses)

    assert at_line["category"] == "wait"
    assert "买点价和最后一道线都在 12.48" in at_line["reason"]
    assert below["category"] == "avoid"


def test_holding_near_zone_lower_enters_add_zone():
    levels = {"s1": 10.0, "s2": 9.5, "ma5": 9.8, "buy_lo": 10.6, "buy_hi": 10.9}

    add = alerts.classify_stock_plan("holding", levels, _quote(10.6), NOW)
    hold = alerts.classify_stock_plan("holding", levels, _quote(10.8), NOW)

    assert add["category"] == "add"
    assert hold["category"] == "hold"


def test_build_stock_plans_deduplicates_and_holding_semantics_win():
    _add_holding(1, "000001", "平安银行")
    _add_source(1, "000001", "平安银行", "journal",
                {"s1": 99.0, "s2": 98.0, "buy_lo": 99.0, "buy_hi": 100.0})
    _add_source(1, "000001", "平安银行", "holding",
                {"s1": 10.0, "s2": 9.5, "ma5": 9.8,
                 "buy_lo": 10.0, "buy_hi": 10.5})
    _add_source(1, "600519", "贵州茅台", "journal",
                {"s1": 10.0, "s2": 9.5, "buy_lo": 10.0, "buy_hi": 10.5},
                invalid_reason="s1_open_mismatch")
    journal_rule = _add_rule(
        1, "000001", "平安银行", "journal", "s1", "touch", 99.0,
        confirm_bars=2)
    holding_rule = _add_rule(
        1, "000001", "平安银行", "holding", "s1", "touch", 10.0,
        confirm_bars=2)

    plans = alerts.build_stock_plans(DAY, 1, quotes={
        "000001": _quote(9.98, name="平安银行"),
        "600519": _quote(10.0, name="贵州茅台"),
    }, now=NOW)

    assert len(plans) == 2
    by_code = {plan["code"]: plan for plan in plans}
    assert by_code["000001"]["role"] == "holding"
    assert by_code["000001"]["category"] == "add"
    assert by_code["000001"]["rule_ids"] == [holding_rule]
    assert journal_rule not in by_code["000001"]["rule_ids"]
    assert by_code["600519"]["category"] == "data_pending"
    assert by_code["600519"]["rule_ids"] == []
    assert alerts.plan_summary(plans) == {
        "holding_count": 1, "watchlist_count": 1, "data_pending_count": 1,
    }


def test_build_stock_plans_recovers_legacy_journal_rules_with_holding_sources():
    """持仓来源先写入时，旧库里的 journal 规则仍要逐只恢复为观察计划。"""
    _add_holding(1, "600519", "贵州茅台")
    _add_source(1, "600519", "贵州茅台", "holding",
                {"s1": 20.0, "s2": 19.5, "ma5": 19.8})
    _add_rule(1, "600519", "贵州茅台", "holding", "s1", "touch", 20.0)
    journal_rule = _add_rule(
        1, "002578", "闽发铝业", "journal", "s1", "touch", 10.0,
        confirm_bars=2)

    plans = alerts.build_stock_plans(DAY, 1, quotes={
        "600519": _quote(20.5, name="贵州茅台"),
        "002578": _quote(10.2, name="闽发铝业"),
    }, now=NOW)

    by_code = {plan["code"]: plan for plan in plans}
    assert by_code["600519"]["role"] == "holding"
    assert by_code["002578"]["role"] == "journal"
    assert by_code["002578"]["rule_ids"] == [journal_rule]
    assert by_code["002578"]["category"] == "wait"
    assert alerts.plan_summary(plans)["watchlist_count"] == 1


def test_build_stock_plans_exposes_t1_sellable_and_locked_shares():
    portfolio.init_db()
    auth.ensure_user_id_columns()
    portfolio.add_holding(
        1, "000001", 10.0, 300, "平安银行",
        pnl_start_date=DAY,
        pnl_start_shares=300,
        pnl_start_cash=3000,
    )
    _add_source(1, "000001", "平安银行", "holding",
                {"s1": 10.0, "s2": 9.5, "ma5": 9.8,
                 "buy_lo": 10.0, "buy_hi": 10.5})
    _add_rule(1, "000001", "平安银行", "holding", "s2", "break_below", 9.5)

    plan = alerts.build_stock_plans(
        DAY, 1, quotes={"000001": _quote(9.4, name="平安银行")}, now=NOW)[0]

    assert plan["position"]["shares"] == 300.0
    assert plan["position"]["today_buy_shares"] == 300.0
    assert plan["position"]["sellable_shares"] == 0.0
    assert plan["position"]["locked_shares"] == 300.0
    assert plan["position"]["t1_locked"] is True


def test_clearing_holding_restores_journal_plan():
    _add_holding(1, "000001", "平安银行")
    _add_source(1, "000001", "平安银行", "journal",
                {"s1": 10.0, "s2": 9.5, "buy_lo": 10.0, "buy_hi": 10.5})
    _add_source(1, "000001", "平安银行", "holding",
                {"s1": 10.0, "s2": 9.5, "ma5": 9.8,
                 "buy_lo": 10.0, "buy_hi": 10.5})
    journal_rule = _add_rule(
        1, "000001", "平安银行", "journal", "s1", "touch", 10.0,
        confirm_bars=2)
    _add_rule(
        1, "000001", "平安银行", "holding", "s1", "touch", 10.0,
        confirm_bars=2)

    with db.get_conn() as conn:
        conn.execute("DELETE FROM holdings WHERE user_id=1")
    plans = alerts.build_stock_plans(
        DAY, 1, quotes={"000001": _quote(10.0, name="平安银行")}, now=NOW)

    assert len(plans) == 1
    assert plans[0]["role"] == "journal"
    assert plans[0]["rule_ids"] == [journal_rule]
    assert plans[0]["category"] == "pending_buy"
