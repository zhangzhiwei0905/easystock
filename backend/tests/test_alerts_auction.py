"""竞价摘要：完整计划成员、无规则/无行情成员和用户隔离。"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime
from zoneinfo import ZoneInfo

from services import alerts, auth, db, portfolio

DAY = "2026-11-11"
SH = ZoneInfo("Asia/Shanghai")


def _quote(code: str, name: str, price: float, *, open_=10.0,
           last_close=10.0, change_pct=0.0) -> dict:
    return {
        "name": name,
        "price": price,
        "open": open_,
        "last_close": last_close,
        "change_pct": change_pct,
        "quote_time": f"{DAY.replace('-', '')}092010",
    }


def _add_holding(user_id: int, code: str, name: str) -> None:
    portfolio.init_db()
    auth.ensure_user_id_columns()
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO holdings (user_id, code, name, cost, shares) VALUES (?,?,?,?,?)",
            (user_id, code, name, 10.0, 100),
        )


def _add_source(user_id: int, code: str, name: str, source: str = "journal",
                levels: dict | None = None,
                invalid_reason: str | None = None) -> None:
    alerts.init_db()
    with db.get_conn() as conn:
        conn.execute(
            """INSERT INTO alert_plan_sources (
                   user_id, trade_date, code, name, source, gap_pct,
                   levels_json, invalid_reason, created_at)
               VALUES (?,?,?,?,?,?,?,?,datetime('now'))""",
            (user_id, DAY, code, name, source, 4.0,
             json.dumps(levels or {}, ensure_ascii=False), invalid_reason),
        )


def _add_rule(user_id: int, code: str, name: str, source: str,
              *, line="s2", direction="break_below", level=10.0,
              status="armed", notify=1) -> int:
    alerts.init_db()
    with db.get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO alert_rules (
                   user_id, code, name, source, line, direction, price_level,
                   tolerance, confirm, notify, confirm_bars, trade_date, status,
                   created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,datetime('now'))""",
            (user_id, code, name, source, line, direction, level, 0.0025,
             "tick", notify, 1, DAY, status),
        )
        return int(cur.lastrowid)


def test_plan_auction_digest_never_truncates_and_has_required_fields():
    plans = []
    for index in range(17):
        code = f"{600000 + index:06d}"
        plans.append({
            "code": code,
            "name": f"股票{index}",
            "role": "holding" if index == 0 else "journal",
            "price": None if index == 16 else 10.0 + index / 100,
            "change_pct": 1.2,
            "open": 10.0,
            "gap_pct": 1.0,
            "label": "数据待确认" if index == 16 else "持有区",
        })

    digest = alerts.build_plan_auction_digest(plans, "09:20")
    lines = digest["body"].splitlines()

    assert digest["title"] == "09:20 集合竞价观察｜17只"
    assert digest["stocks"] == 17 and digest["missing"] == 1
    assert len(lines) == 17
    assert all(f"股票{i}" in digest["body"] for i in range(17))
    assert "今开 10.00" in lines[0] and "高开 +1.0%" in lines[0]
    assert "持仓｜持有区" in lines[0]
    assert "暂无有效行情｜观察｜数据待确认" in lines[-1]
    assert "未展开" not in digest["body"]


def test_auction_includes_fired_paused_and_missing_quotes_without_side_effects():
    _add_holding(1, "600519", "贵州茅台")
    _add_source(1, "000001", "平安银行", levels={
        "s1": 10.0, "s2": 9.5, "buy_lo": 10.0, "buy_hi": 10.5,
    })
    fired_id = _add_rule(
        1, "000001", "平安银行", "journal", status="fired", notify=0)
    _add_source(1, "600519", "贵州茅台", "holding", levels={})
    _add_source(1, "300750", "宁德时代", levels={
        "s1": 20.0, "s2": 19.0, "buy_lo": 20.0, "buy_hi": 21.0,
    })
    paused_id = _add_rule(
        1, "300750", "宁德时代", "journal", line="s1", direction="touch",
        level=20.0, status="paused", notify=1)

    clock = datetime.fromisoformat(f"{DAY}T09:20:10").replace(tzinfo=SH)
    calls: list[dict] = []

    def push(title, body, *, sound=None, url=None, group="盯盘"):
        calls.append({"title": title, "body": body})
        return True

    engine = alerts.MonitorEngine(
        now_fn=lambda: clock,
        quote_fn=lambda codes: {
            "000001": _quote("000001", "平安银行", 9.4, change_pct=-6.0),
            "600519": _quote("600519", "贵州茅台", 10.2, change_pct=2.0),
        },
        intraday_fn=lambda code: {"date": DAY, "points": []},
        sleep_fn=lambda seconds: asyncio.sleep(0),
        sync_fn=lambda trade_date: {"ok": True},
        push_fn=push,
    )
    asyncio.run(engine._maybe_auction(clock))

    assert len(calls) == 1
    assert calls[0]["title"] == "09:20 集合竞价观察｜3只"
    assert all(name in calls[0]["body"] for name in ("平安银行", "贵州茅台", "宁德时代"))
    assert "暂无有效行情｜观察｜数据待确认" in calls[0]["body"]
    with db.get_conn() as conn:
        statuses = {
            row["id"]: row["status"]
            for row in conn.execute(
                "SELECT id, status FROM alert_rules WHERE id IN (?,?)",
                (fired_id, paused_id)).fetchall()
        }
    assert statuses == {fired_id: "fired", paused_id: "paused"}
    assert alerts.get_events(DAY, user_id=1) == []


def test_auction_keeps_users_and_members_isolated():
    _add_source(1, "000001", "用户一股票", levels={})
    _add_source(2, "600519", "用户二股票", levels={})
    clock = datetime.fromisoformat(f"{DAY}T09:25:10").replace(tzinfo=SH)
    calls: list[dict] = []

    def push(title, body, *, sound=None, url=None, group="盯盘"):
        calls.append({"title": title, "body": body})
        return True

    engine = alerts.MonitorEngine(
        now_fn=lambda: clock,
        quote_fn=lambda codes: {
            "000001": _quote("000001", "用户一股票", 10.0),
            "600519": _quote("600519", "用户二股票", 20.0),
        },
        intraday_fn=lambda code: {"date": DAY, "points": []},
        sleep_fn=lambda seconds: asyncio.sleep(0),
        sync_fn=lambda trade_date: {"ok": True},
        push_fn=push,
    )
    asyncio.run(engine._maybe_auction(clock))

    assert len(calls) == 2
    assert "用户一股票" in calls[0]["body"] and "用户二股票" not in calls[0]["body"]
    assert "用户二股票" in calls[1]["body"] and "用户一股票" not in calls[1]["body"]
    with db.get_conn() as conn:
        digest_rows = conn.execute(
            """SELECT user_id FROM alert_auction_digests
               WHERE trade_date=? AND slot='09:25' ORDER BY user_id""",
            (DAY,)).fetchall()
    assert [row["user_id"] for row in digest_rows] == [1, 2]


def test_plan_mute_suppresses_auction_digest():
    _add_source(1, "000001", "平安银行", levels={
        "s1": 10.0, "s2": 9.5, "buy_lo": 10.0, "buy_hi": 10.5,
    })
    alerts.set_plan_mute(1, DAY, "000001", True)
    clock = datetime.fromisoformat(f"{DAY}T09:20:10").replace(tzinfo=SH)
    calls: list[dict] = []

    def push(title, body, *, sound=None, url=None, group="盯盘"):
        calls.append({"title": title, "body": body})
        return True

    engine = alerts.MonitorEngine(
        now_fn=lambda: clock,
        quote_fn=lambda codes: {"000001": _quote("000001", "平安银行", 10.0)},
        intraday_fn=lambda code: {"date": DAY, "points": []},
        sleep_fn=lambda seconds: asyncio.sleep(0),
        sync_fn=lambda trade_date: {"ok": True},
        push_fn=push,
    )
    asyncio.run(engine._maybe_auction(clock))

    assert calls == []
    with db.get_conn() as conn:
        row = conn.execute(
            """SELECT COUNT(*) AS n FROM alert_auction_digests
               WHERE user_id=1 AND trade_date=? AND slot='09:20'""",
            (DAY,)).fetchone()
    assert int(row["n"]) == 0
