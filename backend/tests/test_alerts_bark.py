"""盯盘 M3 单测：Bark 客户端 + 引擎推送语义（合并 / 60s 冷却 / 单股日上限 /
失败兜底）+ test-push 路由。全部离线：网络走注入的假 transport / push_fn，
不打外网；DB 与假时钟复用 conftest 与 test_alerts_engine 的工具。
"""
from __future__ import annotations

import asyncio
import json
import logging
from types import SimpleNamespace
from urllib.parse import unquote

from services import alert_settings, alerts, bark, db
from tests.test_alerts_engine import (
    DAY,
    FakeClock,
    Recorder,
    _add_rule,
    _at,
    _engine,
    _events,
    _quote,
    _rule_row,
)


# ═══════════════════════ Bark 客户端（假 transport） ═══════════════════════

def _resp(status: int = 200) -> SimpleNamespace:
    return SimpleNamespace(status_code=status)


def _push_stub(result: bool = True):
    """引擎推送桩：记录 (title, body, sound, url) 并返回给定结果。"""
    calls: list[dict] = []

    def fn(title, body, *, sound=None, url=None, group="盯盘"):
        calls.append({"title": title, "body": body, "sound": sound, "url": url})
        return result

    return fn, calls


def _store_event(*, fired_at: str, delivered: int, role: str, kind: str,
                 line: str = "s2", direction: str = "break_below",
                 level: float = 9.5) -> int:
    alerts.init_db()
    context = {
        "role": role, "action_kind": kind,
        "delivery_status": "delivered" if delivered else "pending",
    }
    with db.get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO alert_events (
                   rule_id, user_id, code, name, trade_date, line, direction,
                   price_level, fired_price, fired_at, context_json,
                   channel, delivered, confirmed)
               VALUES (1, 1, '600519', '贵州茅台', ?, ?, ?, ?, ?, ?, ?,
                       'bark', ?, 1)""",
            (DAY, line, direction, level, level, fired_at,
             json.dumps(context), delivered),
        )
        return int(cur.lastrowid)


def _event_item(event_id: int, *, role: str, kind: str,
                line: str = "s2", direction: str = "break_below",
                level: float = 9.5) -> dict:
    return {
        "event_id": event_id, "user_id": 1, "code": "600519",
        "name": "贵州茅台", "line": line, "direction": direction,
        "label": "最后一道线", "level": level, "price": level - 0.1,
        "change_pct": -2.1, "vol_ratio": 1.8, "limit_flag": "",
        "seq": 1, "next_line": None, "dist_pct": None, "note": "",
        "role": role, "action_kind": kind,
    }


def test_send_bark_silent_without_key(monkeypatch, caplog):
    """BARK_KEY 为空 → 静默禁用：不外呼、记 DEBUG、返回 False。"""
    monkeypatch.setattr(bark, "BARK_KEY", "")

    def boom(*args, **kwargs):
        raise AssertionError("未配置 key 不得发起网络调用")

    with caplog.at_level(logging.DEBUG, logger="services.bark"):
        assert bark.send_bark("t", "b", transport=boom) is False
    assert any("BARK_KEY" in r.message for r in caplog.records)


def test_send_bark_builds_urlencoded_request(monkeypatch):
    """路径三段全部 percent-encode（key/标题/正文含 `/` 也不破坏结构），
    可选参数进 query；超时 5s。"""
    monkeypatch.setattr(bark, "BARK_KEY", "k/ey")
    seen: dict = {}

    def transport(url, params=None, timeout=None):
        seen.update(url=url, params=params, timeout=timeout)
        return _resp()

    title, body = "⚠️ 平安银行 破S2", "现价 14.02/测试"
    assert bark.send_bark(title, body, sound="alarm",
                          url="https://x.com/stock/000001", transport=transport) is True
    parts = seen["url"].split("/")
    assert parts[2] == "api.day.app" and len(parts) == 6
    assert parts[3] == "k%2Fey"                       # key 里的 / 已编码
    assert unquote(parts[4]) == title and unquote(parts[5]) == body
    assert seen["params"] == {"group": "盯盘", "sound": "alarm",
                              "url": "https://x.com/stock/000001"}
    assert seen["timeout"] == 5


def test_send_bark_omits_optional_params(monkeypatch):
    monkeypatch.setattr(bark, "BARK_KEY", "k")
    seen: dict = {}

    def transport(url, params=None, timeout=None):
        seen.update(params=params)
        return _resp()

    assert bark.send_bark("t", "b", transport=transport) is True
    assert seen["params"] == {"group": "盯盘"}


def test_send_bark_retries_then_succeeds(monkeypatch):
    """前两次失败第三次成功 → True；共 3 次尝试、两次 2s 间隔。"""
    monkeypatch.setattr(bark, "BARK_KEY", "k")
    results = [_resp(500), _resp(502), _resp(200)]
    calls, sleeps = [], []

    def transport(url, **kw):
        calls.append(url)
        return results[len(calls) - 1]

    assert bark.send_bark("t", "b", transport=transport,
                          sleep_fn=sleeps.append) is True
    assert len(calls) == 3 and sleeps == [2.0, 2.0]


def test_send_bark_gives_up_after_three_attempts(monkeypatch):
    """一直失败（含 transport 抛异常）→ 3 次后放弃返回 False，不抛异常。"""
    monkeypatch.setattr(bark, "BARK_KEY", "k")
    calls, sleeps = [], []

    def transport(url, **kw):
        calls.append(url)
        if len(calls) == 2:
            raise ConnectionError("网络断")
        return _resp(502)

    assert bark.send_bark("t", "b", transport=transport,
                          sleep_fn=sleeps.append) is False
    assert len(calls) == 3 and sleeps == [2.0, 2.0]


def test_stock_url_follows_app_base_url(monkeypatch):
    monkeypatch.setattr(bark, "APP_BASE_URL", "https://stock.example/")
    assert bark.stock_url("000001") == "https://stock.example/stock/000001"
    monkeypatch.setattr(bark, "APP_BASE_URL", "")
    assert bark.stock_url("000001") == ""    # 未配置 → 推送不带跳转链接


# ═══════════════════════ 下一线计算（推送模板字段） ═══════════════════════

def test_next_line_picks_further_unfired_line():
    """break/touch 取下方最近的未触发线，cross_above 取上方；fired/同价不算。"""
    s2 = _rule_row(_add_rule(line="s2", level=10.0))
    ma5 = _rule_row(_add_rule(line="ma5", level=9.5))
    cross = _rule_row(_add_rule(line="custom", direction="cross_above", level=10.5))
    higher = _rule_row(_add_rule(line="custom", direction="break_below", level=11.0))

    assert alerts._next_line_of(s2) == ("减仓线", 9.5)
    assert alerts._next_line_of(ma5) is None            # 下方没有更远的线
    assert alerts._next_line_of(cross) == ("自设提醒价", 11.0)  # 上方最近
    # 上方线 fired 后不再算"未触发"
    with db.get_conn() as conn:
        conn.execute("UPDATE alert_rules SET status='fired' WHERE id=?", (higher["id"],))
    assert alerts._next_line_of(cross) is None


def test_fire_context_carries_next_line_and_dist():
    """触发事件 context_json 补齐推送模板字段 next_line / dist_pct。"""
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    _add_rule(line="ma5", level=9.5)                    # 下方更远的未触发线
    rid = _add_rule(line="s2", level=10.0, tol=0.01)
    push, calls = _push_stub()
    engine = _engine(clock, rec, quotes={"600519": _quote(9.9)}, push_fn=push)

    asyncio.run(engine.run(max_ticks=1))

    ctx = json.loads(_events()[0]["context_json"])
    assert ctx["next_line"] == "减仓线"
    assert ctx["dist_pct"] == round((9.5 - 9.9) / 9.9 * 100, 2)   # ≈ -4.04
    # 正文含"距下一线"段
    assert "｜距减仓线 -4.0%｜" in calls[0]["body"]


# ═══════════════════════ 推送合并 / 冷却 / 日上限 / 失败兜底 ═══════════════════════

def test_push_merges_same_tick_events_per_stock():
    """同 tick 同股多条规则命中 → 一条推送（多行正文）；异股各一条。"""
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    _add_rule(code="000001", name="平安银行", line="s2", level=10.0, tol=0.01)
    _add_rule(code="000001", name="平安银行", line="ma5", level=10.2, tol=0.01)
    rid_c = _add_rule(line="s2", level=10.0, tol=0.01)  # 600519，另一只票
    push, calls = _push_stub()
    engine = _engine(clock, rec, quotes={
        "000001": _quote(9.5), "600519": _quote(9.5)}, push_fn=push)

    asyncio.run(engine.run(max_ticks=1))

    assert len(calls) == 2                              # 两只票各一条
    first = calls[0]                                    # 派发按 code 排序
    assert first["title"] == "⚠️ 平安银行 到卖点了"
    assert first["sound"] == "alarm"                    # 任一 break → 急促铃声
    lines = first["body"].split("\n")
    # 严重度排序后同向按价位：S2(10.0) 在前；下方更远的线（MA5 已同 tick 触发）
    # 已不算"未触发"，两行都无"距下一线"段（该段由下一个测试单独覆盖）
    assert lines == [
        "现价 9.50（-2.1%）｜跌破 10.00 了｜量比 1.8｜今日第1次",
        "现价 9.50（-2.1%）｜跌破 10.20 了｜量比 1.8｜今日第2次",
    ]
    assert calls[1]["title"] == "⚠️ 贵州茅台 到卖点了"
    evs = _events()
    assert len(evs) == 3 and all(e["delivered"] == 1 for e in evs)
    assert _rule_row(rid_c)["status"] == "fired"


def test_push_mixed_directions_pick_worst_severity():
    """同 tick 合并 break+touch 混合：标题 ⚠️、break 行在前、任一 break →
    alarm 铃声；纯 touch 股：↓ 前缀、默认铃声（sound=None 不传）。"""
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    _add_rule(code="600519", line="s2", level=10.0, tol=0.01)              # break（tick）
    _add_rule(code="600519", line="s1", direction="touch", level=9.7,
              tol=0.01, confirm="tick")                                    # touch+tick 合法组合
    _add_rule(code="000001", name="平安银行", line="s1", direction="touch",
              level=10.2, tol=0.01, confirm="tick")
    push, calls = _push_stub()
    engine = _engine(clock, rec, quotes={
        "600519": _quote(9.7), "000001": _quote(10.2)}, push_fn=push)

    asyncio.run(engine.run(max_ticks=1))

    # 派发按 code 排序：000001（纯 touch）在前
    assert [c["title"] for c in calls] == ["↓ 平安银行 到买点了",
                                           "⚠️ 贵州茅台 提醒价都到了"]
    assert calls[0]["sound"] is None                    # 无 break → 默认铃声
    assert calls[1]["sound"] == "alarm"                 # 任一 break → alarm
    # 混合股正文按严重度排：break 行在前（s1@9.7 先评估 seq=1，s2@10.0 后 seq=2）
    assert calls[1]["body"].split("\n") == [
        "现价 9.70（-2.1%）｜跌破 10.00 了｜量比 1.8｜今日第2次",
        "现价 9.70（-2.1%）｜到 9.70 附近了｜量比 1.8｜今日第1次",
    ]


def test_push_line_omits_missing_optional_segments():
    """正文降级：涨跌幅/量比/下一线/涨跌停缺失时逐段省略，不残留空段。"""
    line = alerts._push_line({"price": 9.9, "line": "s1", "direction": "touch",
                              "level": 10.0, "seq": 1})
    assert line == "现价 9.90｜到 10.00 附近了｜今日第1次"


def test_push_titles_distinguish_observation_holding_add_reduce_and_sell():
    base = {"name": "贵州茅台", "price": 10.0, "seq": 1, "role": "journal",
            "line": "s1", "direction": "touch", "level": 10.0}

    assert alerts._push_title([base]) == "↓ 贵州茅台 到买点附近了"
    assert "到 10.00 附近看 2 分钟" in alerts._push_line(base)
    assert alerts._push_title([
        dict(base, role="holding")
    ]) == "↓ 贵州茅台 到加仓价了"
    assert alerts._push_title([
        dict(base, role="holding", line="ma5", direction="break_below", level=10.2)
    ]) == "⚠️ 贵州茅台 先减一点"
    assert alerts._push_title([
        dict(base, role="holding", line="s2", direction="break_below", level=10.3)
    ]) == "⚠️ 贵州茅台 跌破最后一道线"
    assert alerts._push_title([
        dict(base, line="s2", direction="break_below", level=9.5)
    ]) == "⚠️ 贵州茅台 跌破关键线，今天别碰"
    assert "跌破 9.50 今天不碰" in alerts._push_line(
        dict(base, line="s2", direction="break_below", level=9.5))


def test_push_copy_states_t1_lock_instead_of_implying_immediate_sell():
    locked = {
        "name": "贵州茅台", "price": 9.4, "change_pct": -2.0,
        "seq": 1, "role": "holding", "line": "s2",
        "direction": "break_below", "level": 9.5,
        "today_buy_shares": 500, "sellable_shares": 0,
        "locked_shares": 500, "t1_locked": True,
    }
    partial = dict(
        locked, sellable_shares=100, locked_shares=400,
    )

    assert alerts._push_title([locked]) == "⚠️ 贵州茅台 跌破最后一道线（今日不可卖）"
    assert "跌破 9.50 就走" in alerts._push_line(locked)
    assert "今日买入 500 股，T+1 锁定，明日可卖" in alerts._push_line(locked)
    assert alerts._push_title([partial]) == "⚠️ 贵州茅台 跌破最后一道线（可卖100股）"
    assert "今日可卖 100 股，今日买入锁定 400 股" in alerts._push_line(partial)


def test_push_cooldown_suppresses_within_sixty_seconds():
    """跨 tick 60s 冷却：冷却期内的新事件照常落库但 delivered=0、不再推送。"""
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    _add_rule(line="s2", level=10.0, tol=0.02)          # 破位阈值 9.8
    _add_rule(line="ma5", level=9.6, tol=0.02)          # 破位阈值 9.408
    state = {"i": 0}

    def quote_fn(codes):
        i = state["i"]
        state["i"] += 1
        return {"600519": _quote(9.7 if i == 0 else 9.3)}

    push, calls = _push_stub()
    engine = _engine(clock, rec, quote_fn=quote_fn, push_fn=push)
    asyncio.run(engine.run(max_ticks=2))                # 两 tick 相距 5s

    assert len(calls) == 1                              # 第二次事件不调 send
    evs = _events()                                     # 时间倒序：后触发的在前
    assert [e["line"] for e in evs] == ["ma5", "s2"]
    assert [e["delivered"] for e in evs] == [0, 1]      # 冷却期内仅落库


def test_push_allows_again_after_cooldown_expires():
    """60s 冷却到期后同股新事件恢复推送。"""
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    _add_rule(line="s2", level=10.0, tol=0.02)
    _add_rule(line="ma5", level=9.6, tol=0.02)
    state = {"i": 0}

    def quote_fn(codes):
        i = state["i"]
        state["i"] += 1
        return {"600519": _quote(9.7 if i < 12 else 9.3)}  # 第 13 个 tick 才破 MA5

    push, calls = _push_stub()
    engine = _engine(clock, rec, quote_fn=quote_fn, push_fn=push)
    asyncio.run(engine.run(max_ticks=13))               # 首末触发相距 60s

    assert len(calls) == 2
    assert [c["title"] for c in calls] == ["⚠️ 贵州茅台 到卖点了",
                                           "⚠️ 贵州茅台 到卖点了"]
    assert all(e["delivered"] == 1 for e in _events())


def test_push_daily_cap_three_per_stock():
    """单股单日已推送 ≥3 条 → 新事件仅落库（delivered=0、不调 send）。"""
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    rid = _add_rule(line="s2", level=10.0, tol=0.01)
    with db.get_conn() as conn:                         # 预置当日 3 条已推送
        for idx, at in enumerate(("09:35", "09:45", "09:55")):
            conn.execute(
                """INSERT INTO alert_events (rule_id, user_id, code, name, trade_date,
                       line, direction, price_level, fired_price, fired_at, context_json,
                       channel, delivered, confirmed)
                   VALUES (1, 1, '600519', '贵州茅台', ?, 's2', 'break_below', 10.0,
                       9.9, ?, '{}', 'bark', 1, 1)""",
                (DAY, f"{DAY}T{at}:00+08:00"))
    push, calls = _push_stub()
    engine = _engine(clock, rec, quotes={"600519": _quote(9.9)}, push_fn=push)

    asyncio.run(engine.run(max_ticks=1))

    assert calls == []                                  # 达上限不再外呼
    evs = _events()
    assert len(evs) == 4 and evs[0]["delivered"] == 0 and evs[0]["line"] == "s2"
    assert _rule_row(rid)["status"] == "fired"          # 事件与状态照常


def test_holding_risk_push_bypasses_cooldown_and_daily_cap():
    """减仓/卖出是真正要执行的提醒，不能被同股冷却和日上限压掉。"""
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    for at in ("09:35", "09:45", "10:15:20"):
        _store_event(fired_at=_at(at).isoformat(timespec="seconds"),
                     delivered=1, role="holding", kind="sell")
    risk_id = _store_event(
        fired_at=_at("10:15:30").isoformat(timespec="seconds"),
        delivered=0, role="holding", kind="sell")
    buy_id = _store_event(
        fired_at=_at("10:15:31").isoformat(timespec="seconds"),
        delivered=0, role="journal", kind="open",
        line="s1", direction="touch", level=10.0)
    push, calls = _push_stub()
    engine = _engine(clock, rec, push_fn=push)
    cfg = dict(alert_settings.DEFAULT_SETTINGS)

    asyncio.run(engine._push_one(
        "600519", [_event_item(risk_id, role="holding", kind="sell")],
        clock(), DAY, cfg))

    assert len(calls) == 1
    with db.get_conn() as conn:
        risk_delivered = conn.execute(
            "SELECT delivered FROM alert_events WHERE id=?", (risk_id,)
        ).fetchone()["delivered"]
    assert risk_delivered == 1

    # 普通买点提醒仍受冷却与单股日上限约束（此时两项都已超）。
    asyncio.run(engine._push_one(
        "600519", [_event_item(
            buy_id, role="journal", kind="open", line="s1",
            direction="touch", level=10.0,
        )],
        _at("10:15:32"), DAY, cfg))

    assert len(calls) == 1
    with db.get_conn() as conn:
        buy_delivered = conn.execute(
            "SELECT delivered FROM alert_events WHERE id=?", (buy_id,)
        ).fetchone()["delivered"]
    assert buy_delivered == 0


def test_push_failure_keeps_event_and_loop():
    """推送重试后仍败：delivered 保持 0、事件不丢，循环继续。"""
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    rid = _add_rule(line="s2", level=10.0, tol=0.01)
    push, calls = _push_stub(result=False)
    engine = _engine(clock, rec, quotes={"600519": _quote(9.9)}, push_fn=push)

    asyncio.run(engine.run(max_ticks=2))

    assert len(calls) == 1                              # 只在触发 tick 推过一次
    evs = _events()
    assert len(evs) == 1 and evs[0]["delivered"] == 0   # 事件在库、未标送达
    assert _rule_row(rid)["status"] == "fired"


def test_push_exception_does_not_break_tick(caplog):
    """推送函数抛异常只损失该次推送：事件照落库 delivered=0，
    后续 tick 照常评估并再次尝试推送。"""
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    _add_rule(line="s2", level=10.0, tol=0.01)          # tick1 破位（9.9）
    _add_rule(line="ma5", level=9.6, tol=0.02)          # tick2 才破位（9.3）
    quote_calls: list[list[str]] = []

    def quote_fn(codes):
        quote_calls.append(list(codes))
        return {"600519": _quote(9.9 if len(quote_calls) == 1 else 9.3)}

    def boom(title, body, *, sound=None, url=None, group="盯盘"):
        raise RuntimeError("bark 挂了")

    engine = _engine(clock, rec, quote_fn=quote_fn, push_fn=boom)
    with caplog.at_level(logging.ERROR, logger="services.alerts"):
        asyncio.run(engine.run(max_ticks=2))

    assert len(quote_calls) == 2                        # 第二个 tick 照常评估
    evs = _events()
    assert len(evs) == 2 and all(e["delivered"] == 0 for e in evs)
    assert sum("推送调用异常" in r.message for r in caplog.records) == 2


def test_push_url_only_when_app_base_url_set(monkeypatch):
    """APP_BASE_URL 配置后推送带个股页跳转链接。"""
    monkeypatch.setattr(bark, "APP_BASE_URL", "https://stock.example")
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    _add_rule(line="s2", level=10.0, tol=0.01)
    push, calls = _push_stub()
    engine = _engine(clock, rec, quotes={"600519": _quote(9.9)}, push_fn=push)

    asyncio.run(engine.run(max_ticks=1))

    assert calls[0]["url"] == "https://stock.example/stock/600519"


# ═══════════════════════ POST /api/alerts/test-push ═══════════════════════

def test_test_push_route(monkeypatch):
    """未配置 BARK_KEY → 明确提示（非 500）；已配置 → 送达并回传 delivered=1。"""
    from fastapi.testclient import TestClient

    import main
    from services import admin as admin_service
    monkeypatch.setattr(main, "PORTFOLIO_PASSWORD", "")
    with TestClient(main.app) as c:
        token = c.post("/api/auth/register",
                       json={"username": "push_user", "password": "secret1"}
                       ).json()["token"]
        user_h = {"Authorization": f"Bearer {token}"}
        admin_token = admin_service.create_admin_session()
        h = {"Authorization": f"Bearer {token}", "X-Admin-Token": admin_token}

        assert c.post("/api/alerts/test-push").status_code == 401   # 未授权
        assert c.post("/api/alerts/test-push", headers=user_h).status_code == 401   # 普通用户禁止

        monkeypatch.setattr(bark, "BARK_KEY", "")
        r = c.post("/api/alerts/test-push", headers=h)
        assert r.status_code == 200
        data = r.json()
        assert data["ok"] is False and data["delivered"] == 0
        assert "BARK_KEY" in data["message"]

        monkeypatch.setattr(bark, "BARK_KEY", "fake-key")
        sent: list[tuple[str, str]] = []

        def fake_send(title, body, **kw):
            sent.append((title, body))
            return True

        monkeypatch.setattr(bark, "send_bark", fake_send)
        r = c.post("/api/alerts/test-push", json={"title": "自定义标题",
                                                  "body": "自定义正文"}, headers=h)
        assert r.status_code == 200
        data = r.json()
        assert data["ok"] is True and data["delivered"] == 1
        assert sent == [("自定义标题", "自定义正文")]

        r = c.post("/api/alerts/test-push", headers=h)             # 空体 → 默认文案
        assert r.status_code == 200 and sent[-1][0] == "盯盘推送测试"

        monkeypatch.setattr(bark, "send_bark", lambda t, b, **k: False)
        r = c.post("/api/alerts/test-push", headers=h)
        assert r.json() == {"ok": False, "delivered": 0,
                            "message": "推送失败（已重试 3 次）：请检查 BARK_KEY 是否正确、"
                                       "服务器能否访问 api.day.app"}


def test_test_push_route_returns_200_when_bark_unreachable(monkeypatch):
    """BARK_KEY 已配置但网络不可达：send_bark 吞掉连接异常、重试 3 次后
    返回 False，路由 200 + ok=False，绝不 500（配置/网络问题不是服务端错误）。"""
    from fastapi.testclient import TestClient

    import main
    from services import admin as admin_service
    monkeypatch.setattr(main, "PORTFOLIO_PASSWORD", "")
    monkeypatch.setattr(bark, "BARK_KEY", "fake-key")

    def dead_get(*args, **kwargs):
        raise ConnectionError("网络不可达")

    # 只替换 bark 命名空间里的 requests 引用与 retry 等待，路由其余路径不受影响
    monkeypatch.setattr(bark, "requests", SimpleNamespace(get=dead_get))
    monkeypatch.setattr(bark.time, "sleep", lambda seconds: None)
    with TestClient(main.app) as c:
        token = c.post("/api/auth/register",
                       json={"username": "push_dead", "password": "secret1"}
                       ).json()["token"]
        admin_token = admin_service.create_admin_session()
        r = c.post("/api/alerts/test-push",
                   headers={"Authorization": f"Bearer {token}", "X-Admin-Token": admin_token})

    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is False and data["delivered"] == 0
    assert "推送失败" in data["message"] and "api.day.app" in data["message"]
