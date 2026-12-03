"""Persistent manual plan members, ownership, restart guards and mute behavior."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from services import alerts, auth, db, portfolio

DAY = "2026-11-11"
SH = ZoneInfo("Asia/Shanghai")


def _suggest(code: str, **_):
    return {
        "ok": True, "code": code, "s1": 10.0, "s2": 9.5, "ma5": 9.8,
        "buy_zone": [10.0, 10.5],
    }


@pytest.fixture(autouse=True)
def fake_suggestions(monkeypatch):
    monkeypatch.setattr(alerts, "suggest_levels", _suggest)


def _holding(user_id: int, code: str) -> None:
    portfolio.init_db()
    auth.ensure_user_id_columns()
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO holdings (user_id, code, name, cost, shares) VALUES (?,?,?,?,?)",
            (user_id, code, f"股票{code}", 10.0, 100),
        )


def test_manual_member_is_idempotent_persistent_and_remove_silences_stock():
    first = alerts.create_manual_member(
        "sh600036", "招商银行", trade_date=DAY, user_id=1, kline_fn=_suggest)
    second = alerts.create_manual_member(
        "600036", "招商银行", trade_date=DAY, user_id=1, kline_fn=_suggest)

    assert first["created"] is True and second["created"] is False
    assert len(alerts.get_plan_sources(DAY, 1)) == 1
    assert len(alerts.get_rules(DAY, 1)) == 5
    assert all(rule["plan_managed"] == 1 for rule in alerts.get_rules(DAY, 1))

    next_day = "2026-11-12"
    alerts.sync_manual_members(next_day, user_id=1, kline_fn=_suggest)
    assert alerts.get_plan_sources(next_day, 1)[0]["code"] == "600036"

    with db.get_conn() as conn:
        conn.execute(
            """INSERT INTO alert_plan_sources (
                   user_id, trade_date, code, name, source, levels_json, created_at)
               VALUES (1,?, '600036','招商银行','journal','{}',datetime('now'))""",
            (DAY,),
        )
        conn.execute(
            """INSERT INTO alert_rules (
                   user_id, code, name, source, line, direction, price_level,
                   tolerance, confirm, trade_date, plan_managed, created_at)
               VALUES (1,'600036','招商银行','manual','custom','break_below',
                       9.0,0.0025,'tick',?,0,datetime('now'))""",
            (DAY,),
        )
    # 新语义（线上漏推修复）：移除 = 当日该股全部规则删除（含自设 custom），
    # 跨日自设规则连根删（明日克隆无源），并写当日静音兜底。
    result = alerts.remove_manual_member("600036", trade_date=DAY, user_id=1)

    assert result["today_rules_deleted"] == 6          # 5 条成员线 + 1 条自设
    assert result["recurring_rules_deleted"] == 1      # 当日那条 custom
    assert alerts.get_rules(DAY, 1) == []
    assert alerts.is_plan_muted(1, DAY, "600036")
    assert len(alerts.get_plan_sources(next_day, 1)) == 1


def test_manual_member_notifies_zone_lower_only_when_separated_from_s1(
        monkeypatch):
    def suggest(code: str, **_):
        if code == "000530":
            # 冰山冷热形态：下沿=MA5 高于 S1
            return {"ok": True, "code": code, "s1": 10.71, "s2": 10.71,
                    "ma5": 11.53, "buy_zone": [11.53, 12.06]}
        # 对照：下沿与 S1 重合的建议线位仍只由 S1 提醒
        return _suggest(code)

    # 每次加入成员都会为全部成员重算线位，所以两只股票共用同一份按代码分流的建议
    monkeypatch.setattr(alerts, "suggest_levels", suggest)
    alerts.create_manual_member("000530", "冰山冷热", trade_date=DAY, user_id=1)
    alerts.create_manual_member("600036", "招商银行", trade_date=DAY, user_id=1)

    def zone_lower(code):
        return next(r for r in alerts.get_rules(DAY, 1)
                    if r["code"] == code and r["line"] == "buy_zone"
                    and r["direction"] == "touch")

    assert zone_lower("000530")["notify"] == 1
    assert zone_lower("600036")["notify"] == 0


def test_daily_restart_guard_requires_every_active_user():
    alerts.create_manual_member(
        "600036", "招商银行", trade_date=DAY, user_id=1, kline_fn=_suggest)
    with db.get_conn() as conn:
        conn.execute(
            """INSERT INTO alert_manual_members (user_id, code, name, created_at)
               VALUES (2,'000001','平安银行',datetime('now'))"""
        )

    assert alerts.manual_members_generated(DAY, 1) is True
    assert alerts.manual_members_generated(DAY, 2) is False
    assert alerts.manual_members_generated(DAY) is False

    alerts.sync_manual_members(DAY, user_id=2, kline_fn=_suggest)
    assert alerts.manual_members_generated(DAY) is True
    assert {row["code"] for row in alerts.get_plan_sources(DAY, 2)} == {"000001"}


def test_holding_sync_does_not_let_shadow_manual_plan_replace_holding_rules():
    alerts.create_manual_member(
        "600036", "招商银行", trade_date=DAY, user_id=1, kline_fn=_suggest)
    _holding(1, "600036")

    result = alerts.sync_holding_rules(DAY, user_id=1, kline_fn=_suggest)

    assert result["inserted"] == 5
    active = alerts.get_active_rules(DAY, 1)
    assert len(active) == 5 and {rule["source"] for rule in active} == {"holding"}
    plans = alerts.build_stock_plans(
        DAY, 1, quotes={"600036": {
            "price": 10.2, "quote_time": "20261111101500",
        }})
    assert plans[0]["role"] == "holding" and plans[0]["plan_owner"] == "holding"


def test_plan_mute_keeps_event_but_suppresses_only_automatic_bark():
    alerts.create_manual_member(
        "600036", "招商银行", trade_date=DAY, user_id=1, kline_fn=_suggest)
    rule = next(rule for rule in alerts.get_rules(DAY, 1)
                if rule["line"] == "s1")
    pushed = []
    clock = datetime.fromisoformat(f"{DAY}T10:15:30").replace(tzinfo=SH)
    engine = alerts.MonitorEngine(
        now_fn=lambda: clock,
        quote_fn=lambda codes: {},
        intraday_fn=lambda code: {},
        sleep_fn=lambda seconds: asyncio.sleep(0),
        sync_fn=lambda trade_date: {},
        push_fn=lambda *args, **kwargs: pushed.append((args, kwargs)) or True,
    )

    engine._fire(rule, 10.0, clock, {"change_pct": 1.0})
    alerts.set_plan_mute(1, DAY, "600036", True)
    asyncio.run(engine._dispatch_pushes(clock, DAY))

    events = alerts.get_events(DAY, user_id=1)
    assert pushed == []
    assert len(events) == 1 and events[0]["delivered"] == 0
    context = json.loads(events[0]["context_json"])
    assert context["delivery_status"] == "muted"
    assert context["action_kind"] == "open"


def test_member_mute_and_dashboard_routes_use_authenticated_user(monkeypatch):
    from fastapi.testclient import TestClient

    import main

    monkeypatch.setattr(main, "PORTFOLIO_PASSWORD", "")
    monkeypatch.setattr(alerts, "quotes_snapshot", lambda codes: {
        code: {"name": "招商银行", "price": 10.2, "change_pct": 1.0,
               "quote_time": "20261111101500"}
        for code in codes
    })
    from services import admin as admin_service

    with TestClient(main.app) as client:
        token = client.post(
            "/api/auth/register",
            json={"username": "member_route", "password": "secret1"},
        ).json()["token"]
        user_headers = {"Authorization": f"Bearer {token}"}
        admin_token = admin_service.create_admin_session()
        headers = {"Authorization": f"Bearer {token}", "X-Admin-Token": admin_token}

        assert client.post("/api/alerts/members", json={"code": "600036"}).status_code == 401
        assert client.post("/api/alerts/members", json={"code": "600036"}, headers=user_headers).status_code == 401
        created = client.post(
            "/api/alerts/members", params={"date": DAY},
            json={"code": "600036", "name": "招商银行"}, headers=headers)
        muted = client.put(
            "/api/alerts/members/600036/mute",
            json={"trade_date": DAY, "muted": True}, headers=headers)
        dashboard = client.get(
            "/api/alerts/dashboard", params={"date": DAY}, headers=headers)
        removed = client.delete(
            "/api/alerts/members/600036", params={"date": DAY}, headers=headers)

    assert created.status_code == 200 and created.json()["created"] is True
    assert muted.status_code == 200 and muted.json()["notification"]["muted_today"] is True
    assert dashboard.status_code == 200
    stock = dashboard.json()["stocks"][0]
    assert stock["code"] == "600036" and stock["notification"]["muted_today"] is True
    assert removed.status_code == 200 and removed.json()["removed"] is True


def test_plan_managed_rules_do_not_capture_independent_custom_crud():
    alerts.create_manual_member(
        "600036", "招商银行", trade_date=DAY, user_id=1, kline_fn=_suggest)
    automatic = next(rule for rule in alerts.get_rules(DAY, 1) if rule["line"] == "s1")

    custom, created = alerts.create_manual_rule(
        code="600036", name="招商银行", line="s1", direction="touch",
        price_level=10.0, trade_date=DAY, user_id=1)
    zone = alerts.create_buy_zone_rules(
        code="600036", lo=10.0, hi=10.5, trade_date=DAY, user_id=1)

    assert created is True and custom["id"] != automatic["id"]
    assert custom["plan_managed"] == 0
    assert all(created for _, created in zone)
    assert all(rule["plan_managed"] == 0 for rule, _ in zone)
    with pytest.raises(alerts.RuleError) as update_error:
        alerts.update_manual_rule(automatic["id"], tolerance=0.004, user_id=1)
    assert update_error.value.status_code == 403
    assert alerts.update_manual_rule(
        automatic["id"], status="paused", user_id=1)["status"] == "paused"
    # 新语义：删除自动计划线可行，并写同键静音防止重同步补回
    alerts.delete_manual_rule(automatic["id"], user_id=1)
    assert alerts._get_rule(automatic["id"]) is None

    alerts.delete_manual_rule(custom["id"], user_id=1)
    assert alerts._get_rule(custom["id"]) is None


def test_plan_rule_edit_materializes_and_delete_suppresses_auto_regeneration():
    alerts.create_manual_member(
        "600036", "招商银行", trade_date=DAY, user_id=1, kline_fn=_suggest)
    rules = alerts.get_rules(DAY, 1)
    automatic_s1 = next(rule for rule in rules if rule["line"] == "s1")
    automatic_s2 = next(rule for rule in rules if rule["line"] == "s2")

    edited = alerts.update_manual_rule(
        automatic_s1["id"], price_level=10.3, note="改为自己的买点",
        materialize_plan=True, user_id=1)
    assert edited["plan_managed"] == 0 and edited["auto_level"] == 0
    assert edited["recurring"] == 1 and edited["price_level"] == 10.3
    assert edited["note"] == "改为自己的买点"

    # 当日重同步不会把被接管的 S1 再生成一条自动线
    alerts.sync_manual_members(DAY, user_id=1, kline_fn=_suggest)
    s1_rows = [rule for rule in alerts.get_rules(DAY, 1) if rule["line"] == "s1"]
    assert len(s1_rows) == 1
    assert s1_rows[0]["id"] == automatic_s1["id"]
    assert s1_rows[0]["plan_managed"] == 0

    # 删除自动计划线后加同键静音，同日重同步不再补回
    alerts.delete_manual_rule(automatic_s2["id"], user_id=1)
    assert alerts._get_rule(automatic_s2["id"]) is None
    alerts.sync_manual_members(DAY, user_id=1, kline_fn=_suggest)
    assert not any(
        rule["line"] == "s2" for rule in alerts.get_rules(DAY, 1))

    # 重新添加关注会恢复自动参考线；已被用户接管的 S1 仍保持自定
    alerts.create_manual_member(
        "600036", "招商银行", trade_date=DAY, user_id=1, kline_fn=_suggest)
    restored = alerts.get_rules(DAY, 1)
    assert any(
        rule["line"] == "s2" and rule["plan_managed"] == 1 for rule in restored)
    assert [rule["price_level"] for rule in restored
            if rule["line"] == "s1"] == [10.3]
