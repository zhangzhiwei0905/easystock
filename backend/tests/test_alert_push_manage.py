"""Bark 推送管理：按股静音总开关、彻底移除断根、push-manage 聚合。

背景（线上 2026-11-20 修复）：600715 自设规则（manual plan_managed=0，
recurring=1）每日克隆复活；旧 mute 只拦 holding/journal 角色，拦不住自设
规则 → 盯盘页已移除仍每天收到 bark。
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from services import alerts, db

SH = ZoneInfo("Asia/Shanghai")
DAY = "2026-11-04"      # 周三
NEXT = "2026-11-05"
AFTER = "2026-11-06"


def _at(hhmmss: str, day: str = DAY) -> datetime:
    return datetime.fromisoformat(f"{day}T{hhmmss}").replace(tzinfo=SH)


class FakeClock:
    def __init__(self, start: datetime):
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now = self.now + timedelta(seconds=seconds)


class Recorder:
    def __init__(self, clock: FakeClock):
        self.clock = clock

    async def sleep(self, seconds: float) -> None:
        self.clock.advance(seconds)


def _quote(price, *, change_pct=-9.9, quote_time="20261104093000"):
    return {"name": "文投控股", "price": price, "change_pct": change_pct,
            "vol_ratio": 0.0, "limit_up": 0.0, "limit_down": 0.0,
            "quote_time": quote_time}


def _add_rule(*, code="600715", name="文投控股", line="custom",
              direction="break_below", level=3.25, confirm="tick",
              status="armed", trade_date=DAY, source="manual",
              plan_managed=0, recurring=1, notify=1) -> int:
    alerts.init_db()
    with db.get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO alert_rules (user_id, code, name, source, line, direction,
                   price_level, tolerance, confirm, notify, trade_date, status,
                   plan_managed, recurring, created_at)
               VALUES (1, ?, ?, ?, ?, ?, ?, 0.0025, ?, ?, ?, ?, ?, ?, datetime('now'))""",
            (code, name, source, line, direction, level, confirm, notify,
             trade_date, status, plan_managed, recurring))
        return cur.lastrowid


def _engine(clock, rec, *, quotes, push_fn):
    def sync(trade_date):
        return {"ok": True, "reason": "synced", "trade_date": trade_date,
                "journal": "", "inserted": 0}

    return alerts.MonitorEngine(
        now_fn=clock, quote_fn=lambda codes: dict(quotes),
        intraday_fn=lambda code: {"date": DAY, "prev_close": 3.5, "points": []},
        sleep_fn=rec.sleep, sync_fn=sync, push_fn=push_fn)


def _add_event(code: str, *, delivered=1) -> int:
    with db.get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO alert_events (
                   rule_id, user_id, code, name, trade_date, line, direction,
                   price_level, fired_price, fired_at, context_json,
                   channel, delivered, confirmed)
               VALUES (0, 1, ?, '文投控股', ?, 'custom', 'break_below',
                       3.25, 3.1, ?, '{}', 'bark', ?, 1)""",
            (code, DAY, f"{DAY}T09:30:00+08:00", delivered))
        return cur.lastrowid


def test_mute_is_total_switch_covering_custom_rules():
    """静音升级为按股总开关：自设（manual plan_managed=0）规则触发后
    事件照常落库但 delivery_status=muted，不外呼推送。"""
    _add_rule()                                   # 自设规则 armed
    alerts.set_plan_mute(1, DAY, "600715", True)
    clock = FakeClock(_at("09:31:00"))
    rec = Recorder(clock)
    pushes: list[dict] = []

    def push(title, body, *, sound=None, url=None, group="盯盘"):
        pushes.append({"title": title})
        return True

    engine = _engine(clock, rec, quotes={"600715": _quote(3.1)}, push_fn=push)
    asyncio.run(engine.run(max_ticks=1))

    events = alerts.get_events(DAY, code="600715")
    assert len(events) == 1
    assert events[0]["delivered"] == 0            # 未外呼
    context = json.loads(events[0]["context_json"])
    assert context.get("delivery_status") == "muted"
    assert pushes == []                           # bark 完全静默


def test_remove_kills_recurring_clone_across_days():
    """彻底移除：当日规则全删 + 历史自设规则连根删 → 之后交易日克隆数为 0。"""
    _add_rule(trade_date=DAY)                     # D1 自设（克隆源）
    assert alerts.clone_manual_rules(NEXT) == 1   # D2 正常克隆
    _add_rule(trade_date=NEXT)                    # D2 又手动加了一条
    assert len(alerts.get_rules(NEXT)) == 2

    result = alerts.remove_manual_member("600715", trade_date=NEXT, user_id=1)

    assert result["today_rules_deleted"] == 2
    assert result["recurring_rules_deleted"] == 3   # D1 一条 + D2 克隆与手动两条
    assert alerts.get_rules(NEXT) == []
    with db.get_conn() as conn:                        # D1 也被连根删
        left = conn.execute(
            "SELECT COUNT(*) FROM alert_rules WHERE code='600715'").fetchone()[0]
    assert left == 0
    assert alerts.is_plan_muted(1, NEXT, "600715")     # 当日静音兜底
    assert alerts.clone_manual_rules(AFTER) == 0       # 不再复活


def test_push_manage_rows_aggregates_roles_and_push_counts():
    _add_rule(code="600715", name="文投控股")          # 自设
    _add_event("600715", delivered=1)                  # 今日已推 1 条
    with db.get_conn() as conn:                        # 手动成员（plan 线）
        conn.execute(
            """INSERT INTO alert_plan_sources (
                   user_id, trade_date, code, name, source, levels_json, created_at)
               VALUES (1, ?, '600036', '招商银行', 'manual', '{}', datetime('now'))""",
            (DAY,))
        conn.execute(
            """INSERT INTO alert_rules (user_id, code, name, source, line, direction,
                   price_level, tolerance, confirm, trade_date, status,
                   plan_managed, created_at)
               VALUES (1, '600036', '招商银行', 'manual', 's1', 'touch',
                       10.0, 0.0025, 'minute', ?, 'armed', 1, datetime('now'))""",
            (DAY,))
        conn.execute(
            """INSERT INTO alert_plan_sources (
                   user_id, trade_date, code, name, source, levels_json, created_at)
               VALUES (1, ?, '000063', '中兴通讯', 'journal', '{}', datetime('now'))""",
            (DAY,))
    alerts.set_plan_mute(1, DAY, "600036", True)

    rows = alerts.push_manage_rows(DAY, 1)
    by_code = {r["code"]: r for r in rows}

    assert by_code["600715"]["roles"] == ["自设规则"]
    assert by_code["600715"]["recurring_manual"] is True
    assert by_code["600715"]["pushed_today"] == 1
    assert by_code["600715"]["muted"] is False
    assert by_code["600036"]["roles"] == ["手动成员"]
    assert by_code["600036"]["muted"] is True
    assert by_code["000063"]["roles"] == ["观察池"]   # 竞价摘要来源也入列
    # 已推送的排最前
    assert rows[0]["code"] == "600715"


def test_push_manage_route_auth_and_payload(monkeypatch):
    from fastapi.testclient import TestClient

    import main
    from services import admin as admin_service

    monkeypatch.setattr(main, "PORTFOLIO_PASSWORD", "")
    _add_rule()
    with TestClient(main.app) as client:
        assert client.get("/api/alerts/push-manage").status_code == 401
        token = client.post(
            "/api/auth/register",
            json={"username": "push_manage", "password": "secret1"},
        ).json()["token"]
        assert client.get(
            "/api/alerts/push-manage",
            headers={"Authorization": f"Bearer {token}"},
        ).status_code == 401
        admin_token = admin_service.create_admin_session()
        resp = client.get(
            "/api/alerts/push-manage", params={"date": DAY},
            headers={"Authorization": f"Bearer {token}", "X-Admin-Token": admin_token})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True and data["date"] == DAY
    # 临时库中首个注册用户即 user 1：能看到播种的自设规则行
    assert [r["code"] for r in data["rows"]] == ["600715"]
    assert data["rows"][0]["roles"] == ["自设规则"]
