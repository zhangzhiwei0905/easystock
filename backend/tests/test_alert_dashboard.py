"""Unified command-board projection, action validity and acknowledgements."""
from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from services import alert_dashboard, alerts, auth, db, portfolio

DAY = "2026-11-11"
NOW = datetime.fromisoformat(f"{DAY}T10:15:00").replace(tzinfo=ZoneInfo("Asia/Shanghai"))


def _quote(price: float, name: str = "测试股票") -> dict:
    return {
        "name": name, "price": price, "change_pct": 1.2,
        "open": 9.9, "last_close": 9.8,
        "quote_time": f"{DAY.replace('-', '')}101500",
    }


def _source(code: str, source: str, *, user_id: int = 1,
            invalid_reason: str | None = None) -> None:
    alerts.init_db()
    levels = {"s1": 10.0, "s2": 9.5, "ma5": 9.8,
              "buy_lo": 10.0, "buy_hi": 10.5}
    with db.get_conn() as conn:
        conn.execute(
            """INSERT INTO alert_plan_sources (
                   user_id, trade_date, code, name, source, levels_json,
                   invalid_reason, created_at)
               VALUES (?,?,?,?,?,?,?,datetime('now'))""",
            (user_id, DAY, code, f"股票{code}", source,
             json.dumps(levels), invalid_reason),
        )


def _rule(code: str, source: str, line: str, direction: str, level: float,
          *, user_id: int = 1, status: str = "armed", plan_managed: int = 0,
          notify: int = 1) -> int:
    alerts.init_db()
    with db.get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO alert_rules (
                   user_id, code, name, source, line, direction, price_level,
                   tolerance, confirm, notify, confirm_bars, plan_managed,
                   trade_date, status, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,datetime('now'))""",
            (user_id, code, f"股票{code}", source, line, direction, level, 0.0025,
             "tick" if direction == "break_below" else "minute", notify, 2,
             plan_managed, DAY, status),
        )
        return int(cur.lastrowid)


def _event(rule_id: int, code: str, *, user_id: int = 1, role: str = "journal",
           line: str = "s1", direction: str = "touch", level: float = 10.0,
           kind: str = "open", fired_at: str = f"{DAY}T10:10:00+08:00") -> int:
    key = f"{DAY}:{user_id}:{code}:{kind}:{rule_id}:1"
    context = {
        "role": role, "action_kind": kind, "action_key": key,
        "delivery_status": "delivered",
    }
    with db.get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO alert_events (
                   rule_id, user_id, code, name, trade_date, line, direction,
                   price_level, fired_price, fired_at, context_json,
                   channel, delivered, confirmed)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,'bark',1,1)""",
            (rule_id, user_id, code, f"股票{code}", DAY, line, direction,
             level, level, fired_at, json.dumps(context)),
        )
        return int(cur.lastrowid)


def _holding(code: str, *, user_id: int = 1) -> None:
    portfolio.init_db()
    auth.ensure_user_id_columns()
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO holdings (user_id, code, name, cost, shares) VALUES (?,?,?,?,?)",
            (user_id, code, f"股票{code}", 10.0, 100),
        )


def test_all_pools_exist_and_invalid_holding_keeps_identity_and_sources():
    _holding("000001")
    for source in ("holding", "journal", "manual"):
        _source("000001", source, invalid_reason="kline_unavailable")
    rule_id = _rule("000001", "holding", "s2", "break_below", 9.5)
    _event(rule_id, "000001", role="holding", line="s2",
           direction="break_below", level=9.5, kind="sell")

    payload = alert_dashboard.build_dashboard(DAY, 1, quotes={}, now=NOW)

    assert [pool["id"] for pool in payload["pools"]] == list(alert_dashboard.POOL_IDS)
    assert payload["pools"][-1]["count"] == 1
    assert payload["summary"] == {
        "stock_count": 1, "holding_count": 1, "pending_action_count": 0,
    }
    stock = payload["stocks"][0]
    assert stock["role"] == "holding" and stock["pool"] == "data_pending"
    assert stock["plan_owner"] == "holding"
    assert {source["id"] for source in stock["sources"]} == {
        "holding", "journal", "manual",
    }
    assert stock["decision"]["can_trade"] is False
    assert stock["decision"]["current_action_key"] is None
    assert all(step["status"] == "disabled" for step in stock["steps"])


def test_manual_watch_member_is_in_quote_universe_and_never_gets_sell_steps():
    _source("600036", "manual")
    _rule("600036", "manual", "s1", "touch", 10.0, plan_managed=1)

    assert alerts.get_plan_codes(DAY, 1) == ["600036"]
    assert alerts.get_plan_user_ids(DAY) == [1]
    payload = alert_dashboard.build_dashboard(
        DAY, 1, quotes={"600036": _quote(10.2)}, now=NOW)

    stock = payload["stocks"][0]
    assert stock["role"] == "watch" and stock["plan_owner"] == "manual"
    assert stock["pool"] == "wait"
    assert {step["kind"] for step in stock["steps"]}.isdisjoint({"reduce", "sell"})


def test_buy_zone_position_marks_where_the_price_sits():
    zone = {"buy_lo": 11.53, "buy_hi": 12.06}
    position = alert_dashboard.buy_zone_position

    assert position(zone, 12.67) == {
        "low": 11.53, "high": 12.06, "single_point": False,
        "position": "above", "distance_pct": 5.06,
    }
    assert position(zone, 12.0)["position"] == "inside"
    assert position(zone, 12.0)["distance_pct"] is None
    below = position(zone, 11.40)
    assert (below["position"], below["distance_pct"]) == ("below", -1.13)
    single = position({"buy_lo": 14.53, "buy_hi": 14.53}, 15.0)
    assert (single["single_point"], single["position"]) == (True, "above")
    assert position(zone, None)["position"] == "unknown"
    assert position({"s1": 10.0}, 12.0) is None
    assert position({}, 12.0) is None


def _plan(role: str, category: str, price: float | None, levels: dict,
          reason: str = "") -> dict:
    return {
        "role": role,
        "category": category,
        "price": price,
        "levels": levels,
        "reason": reason,
    }


def test_action_guide_watchlist_waits_for_first_buy_and_uses_deep_line_as_stop():
    """冰山冷热 11-20：第一买点看买入区间下沿，S1 更低时只当最低容忍位。"""
    levels = {"s1": 10.71, "s2": 10.71, "ma5": 11.53,
              "buy_lo": 11.53, "buy_hi": 12.06, "gap_limit": 5.0}

    wait = alert_dashboard.action_guide(
        _plan("journal", "wait", 12.30, levels))
    near = alert_dashboard.action_guide(
        _plan("journal", "pending_buy", 11.54, levels))
    deep = alert_dashboard.action_guide(
        _plan("journal", "buy_signal", 10.72, levels))
    avoid = alert_dashboard.action_guide(
        _plan("journal", "avoid", 10.60, levels))

    assert wait["state"] == "wait" and wait["title"] == "先等，不追"
    assert "11.53" in wait["action"] and "10.71" in wait["invalidation"]
    assert wait["gap_limit"] == 5.0
    assert near["state"] == "near" and "站稳 11.53" in near["action"]
    assert deep["state"] == "wait" and deep["title"] == "到最低容忍位了"
    assert "不是第一买点" in deep["action"] and deep["tone"] == "warning"
    assert avoid["state"] == "avoid" and avoid["title"] == "今天别碰"
    assert avoid["action"] == "先看能不能站回 10.71，站回后再看 11.53"


def test_action_guide_gap_up_avoid_waits_for_pullback_not_reclaim():
    """高开过大不是破位：应等回落，而不是等它重新站回买点。"""
    levels = {"s1": 10.71, "s2": 10.71, "ma5": 11.53,
              "buy_lo": 11.53, "buy_hi": 12.06, "gap_limit": 5.0}
    plan = _plan("journal", "avoid", 12.80, levels,
                 reason="高开 +7.0% 超过不追阈值 5%")

    guide = alert_dashboard.action_guide(plan)

    assert guide["action"] == "等它回落到 11.53 附近再看"
    assert "站回" not in guide["action"]


def test_action_guide_collapses_coincident_buy_and_stop_into_one_line():
    """中京电子 11-20：买点价与最后一道线同为 12.48，只说一条线。"""
    levels = {"s1": 12.48, "s2": 12.48, "buy_lo": 12.48, "buy_hi": 13.11}

    guide = alert_dashboard.action_guide(
        _plan("journal", "wait", 12.48, levels))

    assert guide["single_line"] is True
    assert "买点价和最后一道线都在 12.48" in guide["reason"]
    assert guide["action"] == "站上 12.48 再看，跌破就不碰"
    assert guide["invalidation"] == ""


def test_action_guide_never_calls_a_buy_zone_below_the_stop_a_buy_point():
    """买入区间低于最后一道线时不可执行，页面只保留 S2 这条线。"""
    levels = {"s1": 10.0, "s2": 10.0, "buy_lo": 9.5, "buy_hi": 9.8}

    guide = alert_dashboard.action_guide(
        _plan("journal", "wait", 10.2, levels))

    assert guide["trigger_price"] == 10.0
    assert "9.50" not in guide["action"]
    assert guide["single_line"] is True


def test_action_guide_holding_uses_s2_as_last_line_and_hides_lower_ma5():
    """真视通 11-20：S2 在 MA5 上方时，最后一道线是 S2，MA5 不作为更早提醒。"""
    levels = {"s1": 14.53, "s2": 14.53, "ma5": 12.52}

    hold = alert_dashboard.action_guide(
        _plan("holding", "hold", 14.80, levels))
    sell = alert_dashboard.action_guide(
        _plan("holding", "sell", 14.40, levels))

    assert hold["state"] == "hold" and hold["title"] == "拿着，不用动"
    assert "跌破 14.53 就走" == hold["action"]
    assert "12.52" not in hold["action"]
    assert sell["state"] == "sell" and sell["title"] == "按纪律走"
    assert "14.53" in sell["reason"]


def test_action_guide_holding_uses_ma5_only_when_it_is_the_earlier_warning():
    levels = {"s1": 10.0, "s2": 9.5, "ma5": 9.8}

    hold = alert_dashboard.action_guide(
        _plan("holding", "hold", 10.2, levels))
    reduce = alert_dashboard.action_guide(
        _plan("holding", "reduce", 9.7, levels))
    sell = alert_dashboard.action_guide(
        _plan("holding", "sell", 9.4, levels))

    assert hold["action"] == "跌破 9.80 先减"
    assert hold["invalidation"] == "跌破 9.50 再走"
    assert reduce["state"] == "reduce" and reduce["title"] == "先减一点"
    assert "9.50" in reduce["invalidation"]
    assert sell["state"] == "sell" and "9.50" in sell["reason"]


def test_action_guide_keeps_t1_lock_in_holding_instruction():
    """今日买入锁定：不能喊“今天就卖”，应提示明天按纪律处理。"""
    levels = {"s1": 14.53, "s2": 14.53, "ma5": 12.52}
    locked = _plan("holding", "sell", 14.40, levels)
    locked["position"] = {
        "sellable_shares": 0, "locked_shares": 500, "t1_locked": True,
    }
    partial = _plan("holding", "reduce", 9.70, {"s1": 10.0, "s2": 9.5, "ma5": 9.8})
    partial["position"] = {
        "sellable_shares": 100, "locked_shares": 400, "t1_locked": True,
    }

    all_locked = alert_dashboard.action_guide(locked)
    can_reduce = alert_dashboard.action_guide(partial)

    assert all_locked["title"] == "今天不能卖"
    assert "明天" in all_locked["action"] and "不补仓" in all_locked["action"]
    assert "500 股锁定" in all_locked["reason"]
    assert can_reduce["title"] == "先减一点"
    assert "今天可卖 100 股" in can_reduce["reason"]


def test_action_guide_ignores_inverted_buy_zone_and_reports_data_pending():
    """MA5 在上方导致区间倒挂时，不用 exchange 后的假区间当第一买点。"""
    levels = {"s1": 187.94, "s2": 184.96, "ma5": 202.24,
              "buy_lo": 202.24, "buy_hi": 187.94}

    guide = alert_dashboard.action_guide(
        _plan("journal", "wait", 191.78, levels))
    pending = alert_dashboard.action_guide(
        _plan("journal", "data_pending", None, {}))

    assert guide["trigger_price"] == 187.94
    assert "202.24" not in guide["action"]
    assert pending["state"] == "data_pending"
    assert pending["title"] == "先等等，数据没到"


def test_dashboard_exposes_zone_but_hides_it_for_invalid_plans():
    _source("000530", "journal")
    _source("600036", "manual", invalid_reason="kline_unavailable")

    payload = alert_dashboard.build_dashboard(
        DAY, 1, quotes={"000530": _quote(12.67, "冰山冷热")}, now=NOW)

    by_code = {stock["code"]: stock for stock in payload["stocks"]}
    zone = by_code["000530"]["buy_zone"]
    assert (zone["low"], zone["high"], zone["position"]) == (10.0, 10.5, "above")
    assert by_code["600036"]["pool"] == "data_pending"
    assert by_code["600036"]["buy_zone"] is None


def test_dashboard_keeps_zone_before_quotes_arrive_but_hides_invalid_levels():
    """开盘前行情被判为未到：区间仍要展示（位置 unknown）；只有线位校验失败才隐藏。"""
    _source("000530", "journal")
    _rule("000530", "journal", "s1", "touch", 10.0)
    _source("600036", "manual", invalid_reason="kline_unavailable")

    payload = alert_dashboard.build_dashboard(DAY, 1, quotes={}, now=NOW)

    by_code = {stock["code"]: stock for stock in payload["stocks"]}
    assert by_code["000530"]["pool"] == "data_pending"
    zone = by_code["000530"]["buy_zone"]
    assert (zone["low"], zone["high"], zone["position"]) == (10.0, 10.5, "unknown")
    assert by_code["600036"]["pool"] == "data_pending"
    assert by_code["600036"]["buy_zone"] is None

    # 线上实际场景（2026-11-24 09:03–09:08）：开盘前快照时间戳仍是上一交易日，被判停牌
    stale = dict(_quote(12.67), quote_time="20261123150003")
    payload = alert_dashboard.build_dashboard(DAY, 1, quotes={"000530": stale}, now=NOW)
    stock = next(s for s in payload["stocks"] if s["code"] == "000530")
    assert stock["quote"]["status"] == "missing"
    assert stock["buy_zone"]["position"] == "unknown"


def test_dashboard_exposes_intraday_suggestion_per_stock():
    """每只股票都带一份盘中建议：下沿取今日开盘价（高于计划五日线时），上沿是现价。"""
    _source("000530", "journal")
    _rule("000530", "journal", "s1", "touch", 10.0)
    _source("600036", "manual", invalid_reason="kline_unavailable")

    payload = alert_dashboard.build_dashboard(
        DAY, 1,
        quotes={"000530": dict(_quote(10.6), open=10.3, last_close=10.0)}, now=NOW)

    by_code = {stock["code"]: stock for stock in payload["stocks"]}
    zone = by_code["000530"]["suggestion"]
    assert zone["status"] == "active"
    assert (zone["low"], zone["high"], zone["basis"]) == (10.3, 10.6, "open")
    assert (zone["ma5"], zone["ma5_source"]) == (9.8, "plan")   # 测试里日K不可得，退回计划线位
    # 线位校验失败的计划不给建议
    assert by_code["600036"]["suggestion"] is None


def test_dashboard_suggestion_waits_for_the_open():
    _source("000530", "journal")
    _rule("000530", "journal", "s1", "touch", 10.0)

    no_quote = alert_dashboard.build_dashboard(DAY, 1, quotes={}, now=NOW)
    pre_open = alert_dashboard.build_dashboard(
        DAY, 1,
        quotes={"000530": dict(_quote(10.0), open=0.0, last_close=10.0)}, now=NOW)

    assert no_quote["stocks"][0]["suggestion"]["status"] == "pending"
    assert pre_open["stocks"][0]["suggestion"]["status"] == "pending"


def test_action_queue_ack_is_idempotent_user_scoped_and_stale_action_disappears():
    _source("000678", "journal")
    rule_id = _rule("000678", "journal", "s1", "touch", 10.0, status="fired")
    event_id = _event(rule_id, "000678")
    quotes = {"000678": _quote(10.0)}

    payload = alert_dashboard.build_dashboard(DAY, 1, quotes=quotes, now=NOW)
    assert payload["summary"]["pending_action_count"] == 1
    action = payload["actions"][0]
    assert action["event_id"] == event_id and action["kind"] == "open"
    assert action["action_key"] == f"{DAY}:1:000678:open:{rule_id}:1"

    first = alert_dashboard.acknowledge_action(event_id, 1)
    second = alert_dashboard.acknowledge_action(event_id, 1)
    assert first == second
    assert alert_dashboard.acknowledge_action(event_id, 2) is None
    assert alert_dashboard.build_dashboard(
        DAY, 1, quotes=quotes, now=NOW)["actions"] == []

    with db.get_conn() as conn:
        conn.execute("DELETE FROM alert_action_acks WHERE event_id=?", (event_id,))
    recovered = alert_dashboard.build_dashboard(
        DAY, 1, quotes={"000678": _quote(10.3)}, now=NOW)
    assert recovered["stocks"][0]["pool"] == "wait"
    assert recovered["actions"] == []
    assert len(alerts.get_events(DAY, user_id=1)) == 1


def test_non_holding_sell_like_event_becomes_avoid_not_sell():
    _source("000002", "journal")
    rule_id = _rule("000002", "journal", "s2", "break_below", 9.5, notify=0)
    _event(rule_id, "000002", line="s2", direction="break_below",
           level=9.5, kind="")

    payload = alert_dashboard.build_dashboard(
        DAY, 1, quotes={"000002": _quote(9.4)}, now=NOW)

    assert payload["stocks"][0]["pool"] == "avoid"
    assert len(payload["actions"]) == 1
    action = payload["actions"][0]
    assert (action["kind"], action["label"]) == ("avoid", "今天别碰")
    assert action["reference"] == {"price": 9.5}
    assert all(step["kind"] != "sell" for step in payload["stocks"][0]["steps"])


def test_custom_only_action_is_compatible_and_invalidates_after_price_recovers():
    rule_id = _rule("600519", "manual", "custom", "break_below", 9.5)
    _event(rule_id, "600519", role="manual", line="custom",
           direction="break_below", level=9.5, kind="custom")

    triggered = alert_dashboard.build_dashboard(
        DAY, 1, quotes={"600519": _quote(9.4)}, now=NOW)
    recovered = alert_dashboard.build_dashboard(
        DAY, 1, quotes={"600519": _quote(9.8)}, now=NOW)

    assert triggered["stocks"] == []
    assert len(triggered["actions"]) == 1
    assert triggered["actions"][0]["kind"] == "custom"
    assert recovered["actions"] == []


def test_event_from_previous_rule_owner_cannot_stay_as_current_action():
    _source("600036", "manual")
    manual_rule = _rule("600036", "manual", "s1", "touch", 10.0,
                        status="fired", plan_managed=1)
    _event(999999, "600036", role="journal", kind="open")

    payload = alert_dashboard.build_dashboard(
        DAY, 1, quotes={"600036": _quote(10.0)}, now=NOW)

    assert payload["stocks"][0]["plan_owner"] == "manual"
    assert payload["stocks"][0]["rule_ids"] == [manual_rule]
    assert payload["stocks"][0]["decision"]["current_action_key"] is None
    assert payload["actions"] == []


def test_build_dashboard_enriches_quote_orderbook_and_axis_rules():
    _source("000001", "journal")
    s1_id = _rule("000001", "journal", "s1", "touch", 10.0)
    custom_id = _rule("000001", "manual", "custom", "cross_above", 10.8)
    _rule("000001", "manual", "pct", "cross_above", 3.0)

    rich_quote = {
        **_quote(10.2),
        "high": 10.35,
        "low": 9.92,
        "vol_ratio": 1.65,
        "turnover_pct": 4.2,
        "amount_wan": 52800.0,
        "amplitude_pct": 4.39,
        "limit_up": 10.78,
        "limit_down": 8.82,
        "bids": [
            {"price": 10.19, "vol": 300.0},
            {"price": 10.18, "vol": 200.0},
            {"price": 0.0, "vol": 0.0},
        ],
        "asks": [
            {"price": 10.20, "vol": 150.0},
            {"price": 10.21, "vol": 100.0},
        ],
    }
    payload = alert_dashboard.build_dashboard(
        DAY, 1, quotes={"000001": rich_quote}, now=NOW)
    stock = payload["stocks"][0]
    q = stock["quote"]
    assert (q["high"], q["low"], q["vol_ratio"]) == (10.35, 9.92, 1.65)
    assert (q["turnover_pct"], q["amount_wan"], q["amplitude_pct"]) == (4.2, 52800.0, 4.39)
    assert (q["limit_up"], q["limit_down"]) == (10.78, 8.82)
    assert q["bids"] == [{"price": 10.19, "vol": 300.0}, {"price": 10.18, "vol": 200.0}]
    assert q["asks"] == [{"price": 10.20, "vol": 150.0}, {"price": 10.21, "vol": 100.0}]
    # (500 - 250) / 750 * 100 = 33.3
    assert q["weibi"] == 33.3

    axis_ids = {r["id"] for r in stock["axis_rules"]}
    assert axis_ids == {s1_id, custom_id}
    assert all(r["line"] != "pct" for r in stock["axis_rules"])

    # Empty / minimal quote safely defaults to None / []
    minimal = alert_dashboard.build_dashboard(
        DAY, 1, quotes={"000001": _quote(10.2)}, now=NOW)["stocks"][0]["quote"]
    assert minimal["high"] is None and minimal["bids"] == [] and minimal["weibi"] is None


def test_market_pulse_route_returns_ordered_indices(monkeypatch):
    from fastapi.testclient import TestClient

    import cache
    import main
    from services import admin as admin_service, astock

    cache.clear_cache()
    monkeypatch.setattr(main, "PORTFOLIO_PASSWORD", "")
    monkeypatch.setattr(
        astock,
        "tencent_index_quote",
        lambda symbols: {
            "000001": {"code": "000001", "name": "上证指数", "price": 3300.5, "change_pct": 0.62},
            "399006": {"code": "399006", "name": "创业板指", "price": 2210.1, "change_pct": -0.35},
        },
    )

    with TestClient(main.app) as client:
        token = client.post(
            "/api/auth/register",
            json={"username": "pulse_user", "password": "secret1"},
        ).json()["token"]
        # 普通用户访问 /api/alerts/market-pulse 被拒，但可访问 /api/portfolio/market-pulse
        assert client.get(
            "/api/alerts/market-pulse",
            headers={"Authorization": f"Bearer {token}"},
        ).status_code == 401
        pub_resp = client.get("/api/portfolio/market-pulse")
        assert pub_resp.status_code == 200

        admin_token = admin_service.create_admin_session()
        resp = client.get(
            "/api/alerts/market-pulse",
            headers={"Authorization": f"Bearer {token}", "X-Admin-Token": admin_token},
        )
        assert resp.status_code == 200
        assert resp.json() == {
            "indices": [
                {"code": "000001", "name": "上证指数", "price": 3300.5, "change_pct": 0.62},
                {"code": "399006", "name": "创业板指", "price": 2210.1, "change_pct": -0.35},
            ]
        }
