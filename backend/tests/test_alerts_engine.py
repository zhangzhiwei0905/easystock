"""盯盘 M2 单测：判定纯函数 + 引擎状态机。

时间全部走假时钟注入（不 monkeypatch 时间），行情/分时/同步全 mock，
不打外网；DB 用 conftest 的临时库。交易日历：2026-11-04 是周三、
2026-11-07 是周六、2026-11-09 是周一。
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from config import TTL_ALERTS, TTL_REALTIME
from services import alerts, db

SH = ZoneInfo("Asia/Shanghai")
DAY = "2026-11-04"  # 周三


def _at(hhmmss: str, day: str = DAY) -> datetime:
    return datetime.fromisoformat(f"{day}T{hhmmss}").replace(tzinfo=SH)


class FakeClock:
    """注入引擎的假时钟：sleep 推进它，而不是真实时间。"""

    def __init__(self, start: datetime):
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now = self.now + timedelta(seconds=seconds)


class Recorder:
    """假 sleep：记录时长并推进假时钟。"""

    def __init__(self, clock: FakeClock):
        self.clock = clock
        self.sleeps: list[float] = []

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.clock.advance(seconds)


def _quote(price, *, change_pct=-2.1, vol_ratio=1.8, limit_up=None,
           limit_down=None, quote_time="20261104101530", name="贵州茅台"):
    return {"name": name, "price": price, "change_pct": change_pct,
            "vol_ratio": vol_ratio, "limit_up": limit_up or 0.0,
            "limit_down": limit_down or 0.0, "quote_time": quote_time}


def _add_rule(*, code="600519", name="贵州茅台", line="s2",
              direction="break_below", level=10.0, tol=0.01, confirm="tick",
              status="armed", trade_date=DAY, source="manual",
              notify=1, confirm_bars=1) -> int:
    alerts.init_db()
    with db.get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO alert_rules (user_id, code, name, source, line, direction,
                   price_level, tolerance, confirm, notify, confirm_bars,
                   trade_date, status, created_at)
               VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))""",
            (code, name, source, line, direction, level, tol, confirm,
             notify, confirm_bars, trade_date, status))
        return cur.lastrowid


def _rule_row(rule_id: int) -> dict:
    with db.get_conn() as conn:
        row = conn.execute(
            f"SELECT {alerts._RULE_COLUMNS} FROM alert_rules WHERE id=?",
            (rule_id,)).fetchone()
    return dict(row)


def _events() -> list[dict]:
    return alerts.get_events(DAY)


def _silent_push(title, body, *, sound=None, url=None, group="盯盘") -> bool:
    """默认推送桩：恒失败（等价 BARK_KEY 未配置的静默禁用态），
    既有断言的 delivered=0 语义不变，且测试绝不外呼网络。"""
    return False


def _engine(clock, rec, *, quotes=None, quote_fn=None, points=None,
            intraday_fn=None, sync_seen=None, push_fn=None):
    """构造全 mock 引擎；quote/intraday/push 是同步函数（引擎自己丢线程池）。"""
    if quote_fn is None:
        quote_fn = lambda codes: dict(quotes or {})  # noqa: E731
    if intraday_fn is None:
        intraday_fn = lambda code: {"date": DAY, "prev_close": 10.2,
                                    "points": list(points or [])}  # noqa: E731

    def sync(trade_date):
        if sync_seen is not None:
            sync_seen.append(trade_date)
        return {"ok": True, "reason": "synced", "trade_date": trade_date,
                "journal": "2026-11-03.json", "inserted": 0}

    return alerts.MonitorEngine(now_fn=clock, quote_fn=quote_fn,
                                intraday_fn=intraday_fn, sleep_fn=rec.sleep,
                                sync_fn=sync, push_fn=push_fn or _silent_push)


# ═══════════════════════ 判定纯函数 ═══════════════════════

def test_is_trading_now_session_bounds():
    # 上午段 [9:30, 11:30)、下午段 [13:00, 15:00)，整点收市即不评
    assert not alerts.is_trading_now(_at("09:29:59"))
    assert alerts.is_trading_now(_at("09:30:00"))
    assert alerts.is_trading_now(_at("11:29:59"))
    assert not alerts.is_trading_now(_at("11:30:00"))     # 午休整点起
    assert not alerts.is_trading_now(_at("12:59:59"))
    assert alerts.is_trading_now(_at("13:00:00"))
    assert alerts.is_trading_now(_at("14:59:59"))
    assert not alerts.is_trading_now(_at("15:00:00"))     # 收盘整点不再评
    # 周末
    assert not alerts.is_trading_now(_at("10:00:00", "2026-11-07"))   # 周六
    assert not alerts.is_trading_now(_at("10:00:00", "2026-11-08"))   # 周日
    # 时区语义：UTC 01:31 == 上海 09:31（竞价的 01:25 == 上海 09:25 不评）
    assert alerts.is_trading_now(datetime.fromisoformat(
        "2026-11-04T01:31:00+00:00"))
    assert not alerts.is_trading_now(datetime.fromisoformat(
        "2026-11-04T01:25:00+00:00"))


def test_alert_refresh_cadence_is_five_seconds():
    assert alerts.TICK_INTERVAL == 5.0
    assert TTL_ALERTS == 5
    assert TTL_REALTIME == 10


def test_auction_alert_slot_windows():
    assert alerts.auction_alert_slot(_at("09:20:04")) is None
    assert alerts.auction_alert_slot(_at("09:20:05")) == "09:20"
    assert alerts.auction_alert_slot(_at("09:21:34")) == "09:20"
    assert alerts.auction_alert_slot(_at("09:21:36")) is None
    assert alerts.auction_alert_slot(_at("09:25:08")) == "09:25"
    assert alerts.auction_alert_slot(_at("09:26:37")) == "09:25"
    assert alerts.auction_alert_slot(_at("09:26:39")) is None
    assert alerts.auction_alert_slot(_at("09:20:10", "2026-11-07")) is None


def test_build_auction_digest_uses_plain_language_and_severity_order():
    rules = [
        {"code": "600519", "name": "贵州茅台", "line": "s2",
         "direction": "break_below", "price_level": 10.0,
         "tolerance": 0.01, "confirm": "tick"},
        {"code": "000001", "name": "平安银行", "line": "s1",
         "direction": "touch", "price_level": 10.0,
         "tolerance": 0.01, "confirm": "minute"},
        {"code": "603381", "name": "永臻股份", "line": "custom",
         "direction": "break_below", "price_level": 8.0,
         "tolerance": 0.01, "confirm": "tick"},
    ]
    quotes = {
        "600519": _quote(9.9, change_pct=-2.1),
        "000001": _quote(10.0, change_pct=1.2, name="平安银行"),
        "603381": _quote(8.5, change_pct=0.5, name="永臻股份"),
    }

    digest = alerts.build_auction_digest(rules, quotes, "09:20")

    assert digest["title"] == "09:20 集合竞价观察｜3只"
    lines = digest["body"].splitlines()
    assert lines[0].startswith("贵州茅台 9.90")
    assert "到卖点区" in lines[0]
    assert lines[1].startswith("平安银行 10.00")
    assert "到买点区" in lines[1]
    assert lines[2].startswith("永臻股份 8.50")
    assert "卖点" not in lines[2] and "买点" not in lines[2]
    assert "S1" not in digest["body"] and "S2" not in digest["body"]


def test_evaluate_tick_break_touch_cross_and_skip():
    def rule(direction, confirm="tick", level=10.0, tol=0.01):
        return {"id": 1, "code": "600519", "direction": direction,
                "price_level": level, "tolerance": tol, "confirm": confirm}

    brk = rule("break_below")
    assert alerts.evaluate_tick(brk, _quote(9.90)) == alerts.ACTION_FIRE   # 恰穿透容差
    assert alerts.evaluate_tick(brk, _quote(9.91)) == alerts.ACTION_HOLD   # 贴线抖动不算
    assert alerts.evaluate_tick(brk, _quote(8.00)) == alerts.ACTION_FIRE

    tch = rule("touch", confirm="minute")
    assert alerts.evaluate_tick(tch, _quote(9.90)) == alerts.ACTION_WATCH  # 带下沿
    assert alerts.evaluate_tick(tch, _quote(10.10)) == alerts.ACTION_WATCH  # 带上沿
    assert alerts.evaluate_tick(tch, _quote(9.89)) == alerts.ACTION_HOLD
    assert alerts.evaluate_tick(tch, _quote(10.11)) == alerts.ACTION_HOLD

    cross = rule("cross_above", confirm="minute")
    assert alerts.evaluate_tick(cross, _quote(10.00)) == alerts.ACTION_WATCH
    assert alerts.evaluate_tick(cross, _quote(10.05)) == alerts.ACTION_WATCH
    assert alerts.evaluate_tick(cross, _quote(9.99)) == alerts.ACTION_HOLD   # 未站上线位
    assert alerts.evaluate_tick(cross, _quote(10.11)) == alerts.ACTION_HOLD  # 超出带宽

    # 停牌/无行情：None、空 dict、price=0、非法价一律 skip
    for bad in (None, {}, {"price": 0}, {"price": ""}, {"price": "abc"}):
        assert alerts.evaluate_tick(brk, bad) == alerts.ACTION_SKIP


def test_evaluate_minute_uses_latest_completed_bar():
    rule = {"id": 1, "code": "600519", "direction": "touch",
            "price_level": 10.0, "tolerance": 0.01, "confirm": "minute"}
    points = [{"time": "09:30", "price": 10.05},
              {"time": "09:31", "price": 9.80},
              {"time": "09:32", "price": 10.02}]

    # 9:30 的 bar 9:31 后才完成：09:30:40 时无已完成 bar → skip
    assert alerts.evaluate_minute(rule, points, _at("09:30:40")) == alerts.ACTION_SKIP
    # 09:31:30 → 最新已完成 = 09:30 bar（收盘 10.05 在带内）→ confirm
    assert alerts.evaluate_minute(rule, points, _at("09:31:30")) == alerts.ACTION_CONFIRM
    # 09:32:10 → 最新已完成 = 09:31 bar（收盘 9.80 离带）→ leave；未走完的 09:32 bar 不算
    assert alerts.evaluate_minute(rule, points, _at("09:32:10")) == alerts.ACTION_LEAVE
    # 空数据 skip
    assert alerts.evaluate_minute(rule, [], _at("10:00:00")) == alerts.ACTION_SKIP
    # break_below 也能分钟复核（自设跌破+minute 组合）
    brk = dict(rule, direction="break_below")
    assert alerts.evaluate_minute(brk, [{"time": "10:00", "price": 9.9}],
                                  _at("10:01:05")) == alerts.ACTION_CONFIRM


def test_two_bar_confirmation_rejects_single_pin_and_support_break():
    rule = {
        "id": 1,
        "code": "600519",
        "direction": "touch",
        "price_level": 10.0,
        "tolerance": 0.0025,
        "confirm": "minute",
        "confirm_bars": 2,
        "watching_at": f"{DAY}T10:00:05+08:00",
        "s2": 9.5,
        "buy_hi": 10.2,
    }
    single = [{"time": "10:00", "price": 10.02}]
    stable = [
        {"time": "10:00", "price": 10.02},
        {"time": "10:01", "price": 10.03},
    ]
    broke_then_recovered = [
        {"time": "10:00", "price": 10.02},
        {"time": "10:01", "price": 9.90},
        {"time": "10:02", "price": 10.01},
    ]

    first = alerts.minute_confirmation_state(rule, single, _at("10:01:10"))
    confirmed = alerts.minute_confirmation_state(rule, stable, _at("10:02:10"))
    reset = alerts.minute_confirmation_state(
        rule, broke_then_recovered, _at("10:03:10"))

    assert first["action"] == alerts.ACTION_SKIP
    assert first["confirmed_bars"] == 1
    assert confirmed["action"] == alerts.ACTION_CONFIRM
    assert confirmed["confirmed_bars"] == 2
    assert reset["action"] == alerts.ACTION_LEAVE
    assert reset["confirmed_bars"] == 0


def test_zone_lower_confirmation_resets_on_s2_break_or_zone_exit():
    """区间下沿的站稳口径：连续 2 根收在区间内且未跌破 S2，离开即重置。"""
    rule = {
        "id": 1, "code": "000530", "line": "buy_zone", "direction": "touch",
        "price_level": 11.53, "tolerance": 0.0025, "confirm": "minute",
        "confirm_bars": 2, "watching_at": f"{DAY}T10:00:05+08:00",
        "s2": 10.71, "buy_hi": 12.06,
    }
    first = {"time": "10:00", "price": 11.55}
    cases = {
        "broke_s2": [first, {"time": "10:01", "price": 10.65}],
        "above_upper": [first, {"time": "10:01", "price": 12.20}],
        "below_lower": [first, {"time": "10:01", "price": 11.40}],
        "held_to_upper_edge": [first, {"time": "10:01", "price": 12.05}],
    }

    state = alerts.minute_confirmation_state
    leaves = [name for name, points in cases.items()
              if state(rule, points, _at("10:02:10"))["action"] == alerts.ACTION_LEAVE]

    assert leaves == ["broke_s2", "above_upper", "below_lower"]
    held = state(rule, cases["held_to_upper_edge"], _at("10:02:10"))
    assert (held["action"], held["confirmed_bars"]) == (alerts.ACTION_CONFIRM, 2)


def test_stale_quote_guard():
    # 节假日上游停在上个交易日：quote_time 日期非当日 → 引擎按停牌处理
    assert alerts.is_stale_quote({"quote_time": "20261103150003"}, DAY) is True
    assert alerts.is_stale_quote({"quote_time": "20261104101530"}, DAY) is False
    assert alerts.is_stale_quote({}, DAY) is False
    assert alerts.is_stale_quote({"quote_time": ""}, DAY) is False
    assert alerts.is_stale_quote(None, DAY) is False


# ═══════════════════════ 引擎状态机（假时钟） ═══════════════════════

def test_engine_fires_s2_on_tick_pierce():
    """S2（break_below + tick）：快照穿透容差带当 tick 即触发。"""
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    rid = _add_rule(line="s2", direction="break_below", level=10.0,
                    tol=0.01, confirm="tick")
    engine = _engine(clock, rec, quotes={"600519": _quote(9.9)})

    asyncio.run(engine.run(max_ticks=1))

    row = _rule_row(rid)
    assert row["status"] == "fired"
    assert row["fired_price"] == 9.9
    assert row["fired_at"] == "2026-11-04T10:15:30+08:00"
    events = _events()
    assert len(events) == 1
    ev = events[0]
    assert (ev["confirmed"], ev["delivered"], ev["channel"]) == (1, 0, "bark")
    assert ev["fired_price"] == 9.9 and ev["line"] == "s2"
    ctx = json.loads(ev["context_json"])
    # M3 起 context 补推送模板字段：同股无更远的未触发线 → 两者为 None
    assert ctx == {"change_pct": -2.1, "vol_ratio": 1.8, "limit_flag": "",
                   "seq_of_day": 1, "next_line": None, "dist_pct": None,
                   "role": "manual", "action_kind": "custom",
                   "action_key": f"{DAY}:1:600519:custom:{rid}:1", "cycle_no": 1,
                   "reference": {"price": 10.0}, "delivery_status": "pending"}


def test_engine_fires_with_limit_flag_and_seq():
    """涨跌停触线仍报但上下文标注；同股第二次触发 seq_of_day=2。"""
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    rid = _add_rule(line="s2", level=10.0, tol=0.01, confirm="tick")
    # 先落一条同股已确认事件，制造"今日第 1 次"
    with db.get_conn() as conn:
        conn.execute(
            """INSERT INTO alert_events (rule_id, user_id, code, name, trade_date,
                   line, direction, price_level, fired_price, fired_at, context_json,
                   channel, delivered, confirmed)
               VALUES (1, 1, '600519', '贵州茅台', ?, 'ma5', 'break_below', 10.0,
                       9.5, '2026-11-04T09:31:00+08:00', '{}', 'bark', 0, 1)""", (DAY,))
    engine = _engine(clock, rec,
                     quotes={"600519": _quote(8.9, limit_down=8.9, limit_up=11.0)})

    asyncio.run(engine.run(max_ticks=1))

    assert _rule_row(rid)["status"] == "fired"
    ctx = json.loads(_events()[0]["context_json"])
    assert ctx["limit_flag"] == "跌停"
    assert ctx["seq_of_day"] == 2


def test_engine_s1_watch_then_minute_confirm():
    """S1（touch + minute）：入带 → watching → 分钟边界用已完成 bar 收盘确认触发。"""
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    rid = _add_rule(line="s1", direction="touch", level=10.0, tol=0.01,
                    confirm="minute", confirm_bars=2)
    intraday_calls: list[str] = []

    def intraday(code):
        intraday_calls.append(code)
        return {"date": DAY, "prev_close": 10.2, "points": [
            {"time": "10:14", "price": 10.20},
            {"time": "10:15", "price": 10.03},   # 完成于 10:16，收盘在带内
            {"time": "10:16", "price": 10.03},   # 完成于 10:17，累计 2 根
            {"time": "10:17", "price": 10.50},   # 未走完，不得参与复核
        ]}

    engine = _engine(clock, rec, quotes={"600519": _quote(10.02)},
                     intraday_fn=intraday)
    # tick: 10:15:30 → ... → 10:16:00（分钟号变化触发复核）
    asyncio.run(engine.run(max_ticks=19))

    assert _rule_row(rid)["status"] == "fired"
    # fired_price 用确认依据（bar 收盘 10.03），不是快照价 10.02，更不是未完成 bar 10.50
    assert _rule_row(rid)["fired_price"] == 10.03
    assert intraday_calls == ["600519", "600519"]  # 两个分钟边界各复核一次，第三根不拉
    events = _events()
    assert len(events) == 1 and events[0]["confirmed"] == 1


def _bingshan_zone_rules() -> tuple[int, int]:
    """冰山冷热线位的三条相关线，返回 (S2 规则 id, 区间下沿规则 id)。

    S2 是最后一道线但本场景价格在上方；区间上沿静默；下沿 11.53 高于
    S1，按新口径单独提醒（分钟确认 2 根）。
    """
    s2 = _add_rule(line="s2", level=10.71, tol=0.0025, source="journal", notify=1)
    _add_rule(line="buy_zone", direction="cross_above", level=12.06, tol=0.0025,
              confirm="minute", source="journal", notify=0)
    lo = _add_rule(line="buy_zone", direction="touch", level=11.53, tol=0.0025,
                   confirm="minute", source="journal", notify=1, confirm_bars=2)
    return s2, lo


def test_engine_notified_zone_lower_confirms_after_two_bars_and_pushes():
    """区间下沿（touch + minute + notify）：两根已完成分钟K收在区间内才触发并推送。"""
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    s2, rid = _bingshan_zone_rules()
    pushes: list[dict] = []

    def push(title, body, *, sound=None, url=None, group="盯盘"):
        pushes.append({"title": title, "body": body})
        return True

    def intraday(code):
        return {"date": DAY, "prev_close": 12.29, "points": [
            {"time": "10:14", "price": 11.60},
            {"time": "10:15", "price": 11.55},   # 完成于 10:16，收在区间内
            {"time": "10:16", "price": 11.56},   # 完成于 10:17，累计 2 根
            {"time": "10:17", "price": 11.90},   # 未走完，不得参与复核
        ]}

    engine = _engine(clock, rec, quotes={"600519": _quote(11.54)},
                     intraday_fn=intraday, push_fn=push)
    asyncio.run(engine.run(max_ticks=19))

    row = _rule_row(rid)
    assert row["status"] == "fired" and row["fired_price"] == 11.56
    assert _rule_row(s2)["status"] == "armed"      # 静默兄弟线不受影响
    events = _events()
    assert len(events) == 1
    ev = events[0]
    assert (ev["rule_id"], ev["confirmed"], ev["delivered"]) == (rid, 1, 1)
    assert (ev["line"], ev["direction"], ev["price_level"]) == ("buy_zone", "touch", 11.53)
    ctx = json.loads(ev["context_json"])
    assert ctx["action_kind"] == "open"
    assert ctx["reference"] == {"low": 11.53, "high": 12.06}
    assert len(pushes) == 1
    assert pushes[0]["title"] == "↓ 贵州茅台 到买点附近了"
    assert "到 11.53 附近看 2 分钟" in pushes[0]["body"]


def test_engine_zone_lower_single_bar_bounce_is_vetoed_without_push():
    """只有一根分钟K收在区间内即弹离：否决回 armed，事件仅记档，不推送。"""
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    _, rid = _bingshan_zone_rules()
    pushes: list[str] = []

    def push(title, body, *, sound=None, url=None, group="盯盘"):
        pushes.append(title)
        return True

    def intraday(code):
        return {"date": DAY, "prev_close": 12.29, "points": [
            {"time": "10:15", "price": 11.55},   # 第 1 根收在区间内
            {"time": "10:16", "price": 12.40},   # 第 2 根弹回区间上方
        ]}

    engine = _engine(clock, rec, quotes={"600519": _quote(11.54)},
                     intraday_fn=intraday, push_fn=push)
    asyncio.run(engine.run(max_ticks=19))

    row = _rule_row(rid)
    assert row["status"] == "armed" and row["confirmed_bars"] == 0
    events = _events()
    assert len(events) == 1
    assert (events[0]["confirmed"], events[0]["delivered"]) == (0, 0)
    assert pushes == []


def test_silent_rules_update_state_without_event_or_push():
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    s2 = _add_rule(
        line="s2", level=10.0, tol=0.01, source="manual", notify=0)
    ma5 = _add_rule(
        line="ma5", level=10.2, tol=0.01, source="manual", notify=0)
    calls: list[dict] = []

    def push(title, body, *, sound=None, url=None, group="盯盘"):
        calls.append({"title": title, "body": body})
        return True

    engine = _engine(
        clock, rec, quotes={"600519": _quote(9.5)}, push_fn=push)
    asyncio.run(engine.run(max_ticks=1))

    assert _rule_row(s2)["status"] == "fired"
    assert _rule_row(ma5)["status"] == "fired"
    assert alerts.get_events(DAY) == []
    assert calls == []


def test_engine_long_needle_veto_back_to_armed():
    """长针否决：快照入带转 watching，当分钟收盘离带 → 回 armed 并记 confirmed=0。"""
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    rid = _add_rule(line="s1", direction="touch", level=10.0, tol=0.01,
                    confirm="minute")

    def intraday(code):
        return {"date": DAY, "prev_close": 10.2, "points": [
            {"time": "10:15", "price": 10.40},   # 长针扫过后收盘离带
            {"time": "10:16", "price": 10.40},
        ]}

    engine = _engine(clock, rec, quotes={"600519": _quote(10.02)},
                     intraday_fn=intraday)
    asyncio.run(engine.run(max_ticks=7))

    row = _rule_row(rid)
    assert row["status"] == "armed"             # 否决回 armed，可重新入带
    assert row["fired_at"] is None and row["fired_price"] is None
    events = _events()
    assert len(events) == 1
    ev = events[0]
    assert ev["confirmed"] == 0 and ev["delivered"] == 0
    assert ev["fired_price"] == 10.40           # 否决依据 = bar 收盘
    ctx = json.loads(ev["context_json"])
    assert ctx["reason"] == "minute_veto" and ctx["bar_time"] == "10:15"


def test_engine_fired_is_terminal_within_day():
    """fired 当日不重挂：后续 tick 不再评估该规则、不追加事件。"""
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    rid = _add_rule(line="s2", level=10.0, tol=0.01, confirm="tick")
    quote_calls: list[list[str]] = []

    def quote_fn(codes):
        quote_calls.append(list(codes))
        return {"600519": _quote(9.5)}          # 一直保持穿透

    engine = _engine(clock, rec, quote_fn=quote_fn)
    asyncio.run(engine.run(max_ticks=3))

    assert _rule_row(rid)["status"] == "fired"
    assert len(_events()) == 1                  # 只有第一次触发的事件
    # fired 后 get_active_rules 取不到规则，行情也不再拉
    assert quote_calls == [["600519"]]


def test_engine_suspension_skip():
    """停牌（price=0）与行情缺 code：skip，不迁移不落库，loop 正常。"""
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    rid_a = _add_rule(code="600519", line="s2", level=10.0, tol=0.01)
    rid_b = _add_rule(code="000001", name="平安银行", line="ma5", level=11.0,
                      tol=0.01)
    engine = _engine(clock, rec, quotes={
        "600519": _quote(0.0),      # 停牌：腾讯返回 0 价
        # 000001 无快照（code 缺失）
    })
    asyncio.run(engine.run(max_ticks=2))

    assert _rule_row(rid_a)["status"] == "armed"
    assert _rule_row(rid_b)["status"] == "armed"
    assert _events() == []


def test_engine_stale_quote_treated_as_suspended():
    """节假日/隔夜快照（quote_time 非当日）不参与判定。"""
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    rid = _add_rule(line="s2", level=10.0, tol=0.01, source="manual")
    engine = _engine(clock, rec,
                     quotes={"600519": _quote(9.9, quote_time="20261103150003")})
    asyncio.run(engine.run(max_ticks=1))
    assert _rule_row(rid)["status"] == "armed"
    assert _events() == []


def test_engine_quote_exception_keeps_loop_alive(caplog):
    """tick 异常（行情抛错）记日志后继续，下一 tick 恢复并正常触发。"""
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    rid = _add_rule(line="s2", level=10.0, tol=0.01, source="manual")
    calls = {"n": 0}

    def quote_fn(codes):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("上游炸了")
        return {"600519": _quote(9.9)}

    engine = _engine(clock, rec, quote_fn=quote_fn)
    with caplog.at_level(logging.ERROR, logger="services.alerts"):
        asyncio.run(engine.run(max_ticks=2))

    assert calls["n"] == 2                       # loop 存活且重试了行情
    assert _rule_row(rid)["status"] == "fired"   # 第二个 tick 正常触发
    assert len(_events()) == 1
    assert any("盯盘 tick #1 异常" in r.message for r in caplog.records)


def test_engine_empty_quotes_skips_tick():
    """行情整体为空（上游失败返回 {}）：本 tick 放弃，规则不动、loop 存活。"""
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    rid = _add_rule(line="s2", level=10.0, tol=0.01)
    engine = _engine(clock, rec, quotes={})
    asyncio.run(engine.run(max_ticks=2))
    assert _rule_row(rid)["status"] == "armed"
    assert _events() == []


# ═══════════════════════ 非交易时段休眠 ═══════════════════════

def test_engine_sleeps_outside_sessions_without_evaluating():
    """竞价空窗/午休/收盘后/周末：不评估，一次长睡到最近关注点。"""
    cases = [
        (_at("09:27:00"), 180.0),     # 9:25-9:30 竞价：睡到 9:30 开盘
        (_at("11:30:30"), 5370.0),    # 午休：睡到 13:00
        (_at("12:00:00"), 3600.0),    # 午休中段
        (_at("15:00:00"), 64500.0),   # 收盘整点起：睡到次日（周四）08:55
        (_at("10:00:00", "2026-11-07"), 168900.0),  # 周六：睡到周一 08:55
    ]
    for start, expected_delay in cases:
        clock = FakeClock(start)
        quote_calls: list[list[str]] = []

        def quote_fn(codes):
            quote_calls.append(list(codes))
            return {}

        engine = _engine(clock, Recorder(clock), quote_fn=quote_fn)
        delay = asyncio.run(engine._iteration())
        assert quote_calls == [], f"{start} 不应拉行情"
        assert delay == expected_delay, f"{start} 应睡 {expected_delay}s"


def test_engine_wakes_for_auction_digest_nodes():
    clock = FakeClock(_at("09:20:06"))
    engine = _engine(clock, Recorder(clock))
    assert asyncio.run(engine._iteration()) == 302.0  # 09:25:08 定盘快照

    clock.now = _at("09:25:10")
    assert asyncio.run(engine._iteration()) == 290.0  # 09:30 连续竞价开始


def test_engine_auction_digest_is_sent_once_without_firing_rules():
    clock = FakeClock(_at("09:20:10"))
    rid = _add_rule(line="s2", level=10.0, tol=0.01, source="journal")
    calls: list[dict] = []

    def push(title, body, *, sound=None, url=None, group="盯盘"):
        calls.append({"title": title, "body": body, "sound": sound})
        return True

    engine = _engine(clock, Recorder(clock),
                     quotes={"600519": _quote(9.9)}, push_fn=push)
    asyncio.run(engine._maybe_auction(clock.now))
    asyncio.run(engine._maybe_auction(clock.now))

    assert len(calls) == 1
    assert calls[0]["title"] == "09:20 集合竞价观察｜1只"
    assert "观察｜今天别碰" in calls[0]["body"]
    assert _rule_row(rid)["status"] == "armed"
    assert _events() == []
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT delivered FROM alert_auction_digests"
            " WHERE user_id=1 AND trade_date=? AND slot='09:20'",
            (DAY,)).fetchone()
    assert row["delivered"] == 1

    # 模拟进程重启：同一用户/日期/槽位仍由 DB 唯一键去重。
    restarted = _engine(clock, Recorder(clock),
                        quotes={"600519": _quote(9.9)}, push_fn=push)
    asyncio.run(restarted._maybe_auction(clock.now))
    assert len(calls) == 1


def test_engine_sync_once_per_day_and_before_first_session():
    """09:27 醒来先同步，进入 9:30 后不再重复同步（幂等），随后开始评估。

    前置规则用 manual 来源：journal 规则"已生成则跳过同步"（见重启测试），
    manual 规则不受同步影响、也不应阻止当日首次 journal 同步。
    """
    clock = FakeClock(_at("09:27:00"))
    rec = Recorder(clock)
    sync_seen: list[str] = []
    rid = _add_rule(line="custom", level=10.0, tol=0.01, source="manual")
    quote_calls: list[list[str]] = []

    def quote_fn(codes):
        quote_calls.append(list(codes))
        return {"600519": _quote(9.9)}

    engine = _engine(clock, rec, quote_fn=quote_fn, sync_seen=sync_seen)
    # tick1 09:27（同步+睡 180s）→ tick2 09:30:00（已同步过，直接评估并触发）
    asyncio.run(engine.run(max_ticks=2))

    assert sync_seen == [DAY]                    # 当日只同步一次
    assert len(quote_calls) == 1                 # 仅交易时段拉了行情
    assert _rule_row(rid)["status"] == "fired"


def test_engine_restart_keeps_evaluated_state_without_resync():
    """盘中重启：当日 journal 规则已生成（含 fired）时不再同步重建。

    全量替换会把 fired 重置回 armed，导致同一规则当日二次触发——必须跳过。
    """
    clock = FakeClock(_at("14:00:00"))           # 模拟下午重启的新进程
    rec = Recorder(clock)
    sync_seen: list[str] = []
    rid = _add_rule(line="s2", level=10.0, tol=0.01, source="journal")
    with db.get_conn() as conn:                  # 模拟上午已触发
        conn.execute(
            "UPDATE alert_rules SET status='fired',"
            " fired_at='2026-11-04T10:00:00+08:00', fired_price=9.9 WHERE id=?",
            (rid,))
        conn.execute(
            """INSERT INTO alert_events (rule_id, user_id, code, name, trade_date,
                   line, direction, price_level, fired_price, fired_at, context_json,
                   channel, delivered, confirmed)
               VALUES (?, 1, '600519', '贵州茅台', ?, 's2', 'break_below', 10.0,
                       9.9, '2026-11-04T10:00:00+08:00', '{}', 'bark', 0, 1)""",
            (rid, DAY))
    quote_calls: list[list[str]] = []

    def quote_fn(codes):
        quote_calls.append(list(codes))
        return {"600519": _quote(9.5)}           # 下午现价仍穿透

    engine = _engine(clock, rec, quote_fn=quote_fn, sync_seen=sync_seen)
    asyncio.run(engine.run(max_ticks=2))

    assert sync_seen == []                       # 绝不重建当日规则
    row = _rule_row(rid)
    assert row["status"] == "fired"              # fired 终态保留
    assert row["fired_price"] == 9.9
    assert len(_events()) == 1                   # 无二次触发事件
    assert quote_calls == []                     # fired 不入活跃集，不拉行情


def test_engine_no_sync_after_close_or_weekend():
    """15:00 后与周末不同步：T 日 journal 15:10 才落盘，收盘后同步会污染当日规则。"""
    for start in (_at("15:00:00"), _at("10:00:00", "2026-11-07")):
        clock = FakeClock(start)
        rec = Recorder(clock)
        sync_seen: list[str] = []
        engine = _engine(clock, rec, sync_seen=sync_seen)
        asyncio.run(engine.run(max_ticks=1))
        assert sync_seen == [], f"{start} 不应触发同步"


# ═══════════════════════ startup/shutdown 挂载 ═══════════════════════

def test_startup_spawns_monitor_and_shutdown_cancels(monkeypatch):
    """startup 拉起 monitor_loop、shutdown 干净 cancel（无 pending 泄漏）。"""
    from fastapi.testclient import TestClient

    import main

    events: list[str] = []

    async def fake_loop():
        events.append("start")
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            events.append("cancelled")
            raise

    monkeypatch.setattr(alerts, "monitor_loop", fake_loop)
    monkeypatch.setenv("ALERTS_MONITOR", "1")
    with TestClient(main.app) as client:
        assert client.get("/api/health").json() == {"ok": True}
        assert events == ["start"]               # startup 已把引擎跑起来
    assert events == ["start", "cancelled"]      # shutdown cancel 并等待退出
    assert alerts._monitor_task is None


def test_startup_respects_alerts_monitor_env(monkeypatch):
    """ALERTS_MONITOR=0 时 startup 不拉引擎（conftest 默认即此态）。"""
    from fastapi.testclient import TestClient

    import main

    events: list[str] = []

    async def fake_loop():
        events.append("start")
        await asyncio.sleep(0)

    monkeypatch.setattr(alerts, "monitor_loop", fake_loop)
    monkeypatch.setenv("ALERTS_MONITOR", "0")
    with TestClient(main.app):
        assert events == []


# ═══════════════════════ V2 涨跌幅线（line='pct'）判定 ═══════════════════════

def test_evaluate_tick_pct_thresholds():
    """pct 线按当日涨跌幅判定：跌达 -3%（change≤-3）、涨达 +5%（change≥5）、
    停牌/无涨跌幅 skip、未越阈 hold。"""
    rule = {"line": "pct", "direction": "break_below", "price_level": 3.0}
    assert alerts.evaluate_tick(rule, _quote(9.9, change_pct=-3.0)) == alerts.ACTION_FIRE
    assert alerts.evaluate_tick(rule, _quote(9.9, change_pct=-2.99)) == alerts.ACTION_HOLD
    assert alerts.evaluate_tick(rule, _quote(9.9, change_pct=2.0)) == alerts.ACTION_HOLD
    cross = {"line": "pct", "direction": "cross_above", "price_level": 5.0}
    assert alerts.evaluate_tick(cross, _quote(11.0, change_pct=5.0)) == alerts.ACTION_FIRE
    assert alerts.evaluate_tick(cross, _quote(11.0, change_pct=4.9)) == alerts.ACTION_HOLD
    assert alerts.evaluate_tick(rule, None) == alerts.ACTION_SKIP        # 停牌
    bad = {"price": 9.9, "change_pct": None}
    assert alerts.evaluate_tick(rule, bad) == alerts.ACTION_SKIP         # 无涨跌幅


def test_engine_pct_rule_fires_with_pct_copy():
    """挂规则时已越阈 → 首个 tick 即触发；推送标题/正文用涨跌幅专用文案，
    且 pct 线不产生"距下一线"段、不污染价位线的下一线候选。"""
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    rid_pct = _add_rule(line="pct", direction="break_below", level=3.0)
    rid_s2 = _add_rule(line="s2", level=10.0, tol=0.5)      # 远未触发，仅作候选
    from tests.test_alerts_bark import _push_stub           # 函数内导入防循环依赖
    push, calls = _push_stub()
    engine = _engine(clock, rec, quotes={"600519": _quote(9.9, change_pct=-3.2)},
                     push_fn=push)

    asyncio.run(engine.run(max_ticks=1))

    assert _rule_row(rid_pct)["status"] == "fired"
    assert _rule_row(rid_s2)["status"] == "armed"
    assert calls[0]["title"] == "⚠️ 贵州茅台 跌幅达3%"
    assert calls[0]["body"] == ("现价 9.90（-3.2%）｜跌幅达3%｜量比 1.8｜今日第1次")
    # pct 线不参与下一线：s2 手工复核时其候选里没有 pct（此处直接验证纯函数）
    assert alerts._next_line_of(_rule_row(rid_s2)) is None   # 下方无价位线
