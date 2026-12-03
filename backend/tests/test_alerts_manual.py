"""盯盘 M4 单测：手动规则 CRUD（POST 校验/幂等、PATCH 权限与字段、DELETE）、
跨日克隆三态语义（armed/fired 重挂、paused 永不克隆）、引擎重挂与 journal
同步守卫的兼容、_next_line_of 排除 paused。

DB 用 conftest 的临时库；引擎测试注入假时钟，行情/推送全 mock 不打外网。
交易日历：2026-11-03 周二、11-04 周三、11-05 周四、11-06 周五、11-09 周一。
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from services import alerts, db

SH = ZoneInfo("Asia/Shanghai")
DAY = "2026-11-05"  # 周四
PREV = "2026-11-04"  # 周三


def _at(hhmmss: str, day: str = DAY) -> datetime:
    return datetime.fromisoformat(f"{day}T{hhmmss}").replace(tzinfo=SH)


def _add_rule(*, code="600519", name="贵州茅台", line="s2",
              direction="break_below", level=10.0, tol=0.01, confirm="tick",
              status="armed", trade_date=DAY, source="journal",
              note=None, user_id=1) -> int:
    alerts.init_db()
    with db.get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO alert_rules (user_id, code, name, source, line, direction,
                   price_level, tolerance, confirm, trade_date, status, note, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))""",
            (user_id, code, name, source, line, direction, level, tol, confirm,
             trade_date, status, note))
        return cur.lastrowid


def _rule_row(rule_id: int) -> dict:
    with db.get_conn() as conn:
        row = conn.execute(
            f"SELECT {alerts._RULE_COLUMNS} FROM alert_rules WHERE id=?",
            (rule_id,)).fetchone()
    return dict(row)


def _create(**overrides) -> tuple[dict, bool]:
    """create_manual_rule 的快捷入口（默认合法自设规则，落到 DAY）。"""
    payload = dict(code="600519", name="贵州茅台", direction="break_below",
                   price_level=1500.0, tolerance=None, note="", trade_date=DAY)
    payload.update(overrides)
    return alerts.create_manual_rule(**payload)


# ═══════════════════════ 创建：校验 + confirm 推导 + 幂等 ═══════════════════════

def test_create_validates_and_derives_confirm():
    rule, created = _create(code="SZ600519", direction="touch",
                            price_level=1500.0, note=" 回踩买入 ")
    assert created is True
    # code 归一化、note 去空白、line 固定 custom、confirm 随 direction 推导
    assert rule["code"] == "600519" and rule["source"] == "manual"
    assert rule["line"] == "custom" and rule["confirm"] == "minute"
    assert rule["tolerance"] == alerts.DEFAULT_TOLERANCE  # 缺省 0.25%
    assert rule["status"] == "armed" and rule["trade_date"] == DAY
    assert rule["note"] == "回踩买入"

    # name 缺省回填 code；cross_above → minute
    _, _ = alerts.create_manual_rule(code="000001", name="", direction="cross_above",
                                     price_level=11.0, trade_date=DAY)
    cross = next(r for r in alerts.get_rules(DAY) if r["code"] == "000001")
    assert cross["confirm"] == "minute" and cross["direction"] == "cross_above"
    assert cross["name"] == "000001"

    # 非法入参逐项 400
    for overrides in (
        dict(code="abc"),                      # 规范化后非 6 位
        dict(code=""),
        dict(direction="break"),               # direction 非法
        dict(price_level=0),                   # 价位必须 > 0
        dict(price_level=-5.0),
        dict(price_level="abc"),
        dict(tolerance=0),                     # 容差开区间：0 与负数都拒
        dict(tolerance=-0.01),
        dict(tolerance=0.050001),              # 超过上限 5%
    ):
        with pytest.raises(alerts.RuleError) as ei:
            _create(**overrides)
        assert ei.value.status_code == 400
    # 上限 5% 恰好可取
    cap = alerts.create_manual_rule(code="300750", name="宁德时代",
                                    direction="break_below", price_level=1.0,
                                    tolerance=0.05, trade_date=DAY)[0]
    assert cap["tolerance"] == 0.05


def test_create_is_idempotent_on_same_key():
    first, created_first = _create(price_level=1500.0)
    assert created_first is True
    # 同日同股同线型同方向同价位 → 返回已有规则，不新增
    again, created_again = _create(price_level=1500.0, note="不同备注也不新插")
    assert created_again is False and again["id"] == first["id"]
    assert len(alerts.get_rules(DAY)) == 1

    # 同键规则已 fired → 允许再挂一条 armed（用户显式重挂当日已触发价位）
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE alert_rules SET status='fired', fired_at=?, fired_price=? WHERE id=?",
            ("2026-11-05T10:00:00+08:00", 1499.0, first["id"]))
    rearm, created_rearm = _create(price_level=1500.0)
    assert created_rearm is True and rearm["id"] != first["id"]
    assert rearm["status"] == "armed"

    # 价位不同 / 方向不同都不算同键
    _create(price_level=1400.0)
    _create(price_level=1500.0, direction="touch")
    assert len(alerts.get_rules(DAY)) == 4


# ═══════════════════════ 更新/删除：journal 403，manual 受限 ═══════════════════════

def test_update_manual_rule_toggle_and_fields():
    rid = _create(price_level=1500.0)[0]["id"]

    paused = alerts.update_manual_rule(rid, status="paused")
    assert paused["status"] == "paused"
    resumed = alerts.update_manual_rule(rid, status="armed")
    assert resumed["status"] == "armed"

    tuned = alerts.update_manual_rule(rid, tolerance=0.005, note="放宽到0.5%")
    assert tuned["tolerance"] == 0.005 and tuned["note"] == "放宽到0.5%"

    # 非法切换/字段与空 body
    for kwargs in (
        dict(status="fired"),
        dict(status="watching"),
        dict(tolerance=0.06),
        dict(tolerance=0),
    ):
        with pytest.raises(alerts.RuleError) as ei:
            alerts.update_manual_rule(rid, **kwargs)
        assert ei.value.status_code == 400
    with pytest.raises(alerts.RuleError):
        alerts.update_manual_rule(rid)

    # fired 当日终态：不可借 PATCH 切换回 armed/paused
    with db.get_conn() as conn:
        conn.execute("UPDATE alert_rules SET status='fired' WHERE id=?", (rid,))
    with pytest.raises(alerts.RuleError) as ei:
        alerts.update_manual_rule(rid, status="paused")
    assert ei.value.status_code == 400
    # 但 fired 规则仍可改容差/备注（为明日克隆做准备）
    assert alerts.update_manual_rule(rid, tolerance=0.003)["tolerance"] == 0.003


def test_update_and_delete_reject_journal_and_missing():
    """journal 规则：仅 status（V2 当日静音）可改，其余字段 403；删除恒 403。"""
    jid = _add_rule(source="journal", line="s2")
    # V2 起允许当日静音/恢复（新语义已由 test_journal_rule_can_be_muted_for_the_day
    # 覆盖），此处回归其余字段与删除的 403 守卫
    assert alerts.update_manual_rule(jid, status="paused")["status"] == "paused"
    for action, kwargs in (
        (alerts.update_manual_rule, dict(tolerance=0.004)),
        (alerts.update_manual_rule, dict(note="x")),
        (alerts.update_manual_rule, dict(price_level=7.0)),
        (alerts.delete_manual_rule, {}),
    ):
        with pytest.raises(alerts.RuleError) as ei:
            action(jid, **kwargs)
        assert ei.value.status_code == 403

    # 不存在 / 他人规则 → 404
    with pytest.raises(alerts.RuleError) as ei:
        alerts.update_manual_rule(99999, status="paused")
    assert ei.value.status_code == 404
    other = _create(code="000002", price_level=20.0, user_id=2)[0]["id"]
    with pytest.raises(alerts.RuleError) as ei:
        alerts.delete_manual_rule(other, user_id=1)
    assert ei.value.status_code == 404


def test_delete_manual_rule_keeps_events():
    rid = _create(price_level=1500.0)[0]["id"]
    with db.get_conn() as conn:
        conn.execute(
            """INSERT INTO alert_events (rule_id, user_id, code, name, trade_date,
                   line, direction, price_level, fired_price, fired_at, context_json,
                   channel, delivered, confirmed)
               VALUES (?, 1, '600519', '贵州茅台', ?, 'custom', 'break_below',
                       1500.0, 1499.0, '2026-11-05T10:00:00+08:00', '{}', 'bark', 0, 1)""",
            (rid, DAY))

    alerts.delete_manual_rule(rid)

    assert alerts.get_rules(DAY) == []
    # 复盘记录不随规则消失
    events = alerts.get_events(DAY)
    assert len(events) == 1 and events[0]["rule_id"] == rid


# ═══════════════════════ 跨日克隆三态语义 ═══════════════════════

def test_clone_manual_rules_states_and_idempotency():
    # 昨日三态 + journal 规则
    armed = _add_rule(source="manual", line="custom", direction="touch",
                      level=7.05, tol=0.005, confirm="minute", trade_date=PREV,
                      note="回踩买点", status="armed")
    fired = _add_rule(source="manual", line="custom", direction="break_below",
                      level=6.88, trade_date=PREV, status="fired")
    with db.get_conn() as conn:  # fired 规则带上触发痕迹，克隆后必须清掉
        conn.execute(
            "UPDATE alert_rules SET fired_at='2026-11-04T10:00:00+08:00',"
            " fired_price=6.8 WHERE id=?", (fired,))
    _add_rule(source="manual", line="custom", direction="break_below",
              level=6.5, trade_date=PREV, status="paused")   # paused 永不克隆
    _add_rule(source="journal", line="s2", level=6.9, trade_date=PREV)

    cloned = alerts.clone_manual_rules(DAY)
    assert cloned == 2                            # armed + fired 重挂，paused/journal 不动

    rules = {r["price_level"]: r for r in alerts.get_rules(DAY)}
    assert set(rules) == {6.88, 7.05}
    for r in rules.values():                      # 一律克隆为今日 armed
        assert r["status"] == "armed" and r["trade_date"] == DAY
        assert r["source"] == "manual" and r["fired_at"] is None
        assert r["fired_price"] is None
    assert rules[7.05]["note"] == "回踩买点"      # 容差/备注/口径原样带走
    assert rules[7.05]["tolerance"] == 0.005 and rules[7.05]["confirm"] == "minute"

    # 幂等：重复克隆（等价进程重启后再跑）不翻倍
    assert alerts.clone_manual_rules(DAY) == 0
    assert len(alerts.get_rules(DAY)) == 2


def test_clone_picks_latest_earlier_date_and_respects_today_same_key():
    # 周二(11-03)与周五(11-06)各一条：周一(11-09)克隆只取最近的周五，不累积更早的
    _add_rule(source="manual", line="custom", direction="break_below",
              level=9.9, trade_date="2026-11-03")
    _add_rule(source="manual", line="custom", direction="break_below",
              level=10.0, trade_date="2026-11-06")   # 周五
    assert alerts.clone_manual_rules("2026-11-09") == 1
    assert [r["price_level"] for r in alerts.get_rules("2026-11-09")] == [10.0]
    # 重复克隆（等价重启）幂等
    assert alerts.clone_manual_rules("2026-11-09") == 0

    # 周二(11-10)已有同键 fired 规则：周一克隆来的候选被挡下，不当日二次重挂
    _add_rule(source="manual", line="custom", direction="break_below",
              level=10.0, trade_date="2026-11-10", status="fired")
    assert alerts.clone_manual_rules("2026-11-10") == 0
    assert len(alerts.get_rules("2026-11-10")) == 1

    # 周三(11-11)：候选 = 11-10 的 10.0(fired，重挂) → 新克隆为 armed
    assert alerts.clone_manual_rules("2026-11-11") == 1
    assert [r["price_level"] for r in alerts.get_rules("2026-11-11")] == [10.0]


def test_clone_skips_today_paused_added_by_user():
    """用户今日手工暂停的同键规则不被克隆翻版：暂停语义优先于重挂。"""
    _add_rule(source="manual", line="custom", direction="break_below",
              level=8.0, trade_date=PREV)
    _add_rule(source="manual", line="custom", direction="break_below",
              level=8.0, trade_date=DAY, status="paused")
    assert alerts.clone_manual_rules(DAY) == 0
    assert len(alerts.get_rules(DAY)) == 1


# ═══════════════════════ 引擎：重挂与 journal 同步守卫兼容 ═══════════════════════

class FakeClock:
    def __init__(self, start: datetime):
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        from datetime import timedelta
        self.now = self.now + timedelta(seconds=seconds)


def _engine(clock, *, quotes=None, sync_seen=None):
    class Rec:
        async def sleep(self, seconds: float) -> None:
            clock.advance(seconds)

    def quote_fn(codes):
        return dict(quotes or {})

    def sync(trade_date):
        if sync_seen is not None:
            sync_seen.append(trade_date)
        return {"ok": True}

    return alerts.MonitorEngine(
        now_fn=clock, quote_fn=quote_fn,
        intraday_fn=lambda code: {"date": DAY, "points": []},
        sleep_fn=Rec().sleep, sync_fn=sync, push_fn=lambda *a, **k: False)


def test_engine_clones_manual_even_when_journal_generated():
    """journal"当日已生成则跳过同步"的重启守卫不得拦住 manual 重挂（两件事分别判定）。"""
    _add_rule(source="manual", line="custom", direction="break_below",
              level=10.0, tol=0.01, trade_date=PREV)
    _add_rule(source="journal", line="s2", level=12.0, trade_date=DAY)  # 当日 journal 已生成
    clock = FakeClock(_at("09:27:00"))
    sync_seen: list[str] = []

    engine = _engine(clock, quotes={"600519": {"name": "贵州茅台", "price": 9.9,
                                               "quote_time": "20261105093000"}},
                     sync_seen=sync_seen)
    asyncio.run(engine.run(max_ticks=2))         # 09:27 同步环节 → 09:30 评估

    assert sync_seen == []                       # journal 已生成，不重建
    rules = alerts.get_rules(DAY)
    manual = [r for r in rules if r["source"] == "manual"]
    assert len(manual) == 1                      # 昨日规则已重挂为今日 armed 并参与评估
    assert manual[0]["status"] == "fired" and manual[0]["price_level"] == 10.0


def test_engine_clones_manual_once_per_day(monkeypatch):
    _add_rule(source="manual", line="custom", direction="break_below",
              level=10.0, trade_date=PREV)
    calls: list[str] = []
    original = alerts.clone_manual_rules

    def spy(trade_date, **kw):
        calls.append(trade_date)
        return original(trade_date)

    monkeypatch.setattr(alerts, "clone_manual_rules", spy)
    clock = FakeClock(_at("09:10:00"))
    engine = _engine(clock)
    asyncio.run(engine.run(max_ticks=3))         # 三次迭代（都非交易时段）

    assert calls == [DAY]                        # 当日只克隆一次
    assert len([r for r in alerts.get_rules(DAY) if r["source"] == "manual"]) == 1


# ═══════════════════════ _next_line_of 排除 paused（M3 检查遗留） ═══════════════

def test_next_line_excludes_paused_candidates():
    s2 = _rule_row(_add_rule(line="s2", level=10.0))
    _add_rule(line="ma5", level=9.5, status="paused")   # 更近但已暂停
    _add_rule(line="custom", direction="break_below", level=9.0,
              source="manual", status="armed")
    _add_rule(line="custom", direction="break_below", level=8.5,
              source="manual", status="armed", user_id=2)

    # paused 不算"下一线"：取更远的 9.0（自设提醒价）而非暂停的 9.5
    assert alerts._next_line_of(s2) == ("自设提醒价", 9.0)

    # 下方只剩 paused 候选 → 无下一线
    with db.get_conn() as conn:
        conn.execute("DELETE FROM alert_rules WHERE price_level=9.0")
    assert alerts._next_line_of(s2) is None


# ═══════════════════════ 路由层：POST/PATCH/DELETE ═══════════════════════

def test_manual_rules_routes(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import main
    from services import admin as admin_service

    monkeypatch.setattr(main, "PORTFOLIO_PASSWORD", "")
    with TestClient(main.app) as c:
        token = c.post("/api/auth/register",
                       json={"username": "alerts_manual", "password": "secret1"}
                       ).json()["token"]
        admin_token = admin_service.create_admin_session()
        h = {"Authorization": f"Bearer {token}", "X-Admin-Token": admin_token}

        # POST：创建成功（trade_date=当日上海日期）
        r = c.post("/api/alerts/rules", headers=h,
                   json={"code": "600519", "name": "贵州茅台",
                         "direction": "break_below", "price_level": 1500.0})
        assert r.status_code == 200
        body = r.json()
        assert body["created"] is True and body["ok"] is True
        rule = body["rule"]
        today = datetime.now(SH).strftime("%Y-%m-%d")
        assert rule["trade_date"] == today
        assert rule["line"] == "custom" and rule["confirm"] == "tick"

        # POST：同键幂等返回已有规则
        r2 = c.post("/api/alerts/rules", headers=h,
                    json={"code": "600519", "name": "贵州茅台",
                          "direction": "break_below", "price_level": 1500.0})
        assert r2.status_code == 200 and r2.json()["created"] is False
        assert r2.json()["rule"]["id"] == rule["id"]

        # POST：校验失败 400
        assert c.post("/api/alerts/rules", headers=h,
                      json={"code": "600519", "name": "x",
                            "direction": "break", "price_level": 1.0}
                      ).status_code == 400
        assert c.post("/api/alerts/rules", headers=h,
                      json={"code": "600519", "name": "x",
                            "direction": "touch", "price_level": 0}
                      ).status_code == 400

        # PATCH：manual 暂停/恢复、改容差
        rid = rule["id"]
        r = c.patch(f"/api/alerts/rules/{rid}", headers=h,
                    json={"status": "paused"})
        assert r.status_code == 200 and r.json()["rule"]["status"] == "paused"
        r = c.patch(f"/api/alerts/rules/{rid}", headers=h,
                    json={"status": "armed", "tolerance": 0.004})
        assert r.status_code == 200
        assert r.json()["rule"]["status"] == "armed"
        assert r.json()["rule"]["tolerance"] == 0.004
        assert c.patch(f"/api/alerts/rules/{rid}", headers=h,
                       json={"tolerance": 9}).status_code == 400

        # PATCH/DELETE：journal 规则仅 status 可改（V2 当日静音），其余 403、
        # 删除恒 403；不存在 404；未授权 401
        jid = _add_rule(source="journal", line="s2", level=6.88,
                        trade_date=datetime.now(SH).strftime("%Y-%m-%d"))
        r = c.patch(f"/api/alerts/rules/{jid}", headers=h, json={"status": "paused"})
        assert r.status_code == 200 and r.json()["rule"]["status"] == "paused"
        assert c.patch(f"/api/alerts/rules/{jid}", headers=h,
                       json={"tolerance": 0.004}).status_code == 403
        assert c.delete(f"/api/alerts/rules/{jid}", headers=h).status_code == 403
        assert c.patch("/api/alerts/rules/99999", headers=h,
                       json={"status": "paused"}).status_code == 404
        assert c.delete("/api/alerts/rules/99999", headers=h).status_code == 404
        assert c.patch(f"/api/alerts/rules/{rid}",
                       json={"status": "paused"}).status_code == 401
        assert c.delete(f"/api/alerts/rules/{rid}").status_code == 401

        # DELETE：manual 可删，列表不再含该规则
        assert c.delete(f"/api/alerts/rules/{rid}", headers=h).status_code == 200
        rules = c.get("/api/alerts/rules", headers=h).json()["rows"]
        assert rid not in [row["id"] for row in rules]


# ═══════════════════════ V2 涨跌幅规则（line='pct'） ═══════════════════════

def test_create_pct_rule_stores_tick_confirm_and_zero_tolerance():
    """合法 pct 规则：confirm 恒 tick、容差恒 0、auto_level 恒 0；幂等重加。"""
    rule, created = _create(line="pct", direction="break_below", price_level=3.0,
                            tolerance=0.01)
    assert created is True
    assert rule["confirm"] == "tick" and rule["tolerance"] == 0.0
    assert rule["auto_level"] == 0 and rule["line"] == "pct"

    again, created2 = _create(line="pct", direction="break_below", price_level=3.0)
    assert created2 is False and again["id"] == rule["id"]     # 幂等

    cross, _ = _create(line="pct", direction="cross_above", price_level=5.0)
    assert cross["direction"] == "cross_above"                 # 涨达/跌达可并存多档


def test_create_pct_rule_rejects_invalid():
    for overrides in (
        {"direction": None},                                   # 方向必填
        {"direction": "touch"},                                # touch 无语义
        {"direction": "break_below", "auto_level": 1},         # 无重算语义
        {"direction": "break_below", "price_level": 0},        # 阈值 >0
        {"direction": "break_below", "price_level": 101},      # ≤100
    ):
        payload = dict(line="pct", direction="break_below", price_level=3.0)
        payload.update(overrides)
        with pytest.raises(alerts.RuleError):
            alerts.create_manual_rule(**{**dict(code="600519", name="贵州茅台",
                                                tolerance=None, note="",
                                                trade_date=DAY), **payload})


def test_clone_carries_pct_rules_across_days():
    """pct 规则与价位规则同构跨日重挂（不重算、不丢方向）。"""
    _add_rule(line="pct", direction="break_below", level=3.0, source="manual",
              trade_date=PREV)
    cloned = alerts.clone_manual_rules(DAY)
    assert cloned == 1
    rows = alerts.get_rules(DAY)
    pct = [r for r in rows if r["line"] == "pct"]
    assert len(pct) == 1 and pct[0]["direction"] == "break_below"
    assert pct[0]["price_level"] == 3.0 and pct[0]["status"] == "armed"


# ═══════════════ V2 M3：买入区间 / 有效期 / journal 静音 / 改方向 ═══════════════

def test_create_buy_zone_rules_makes_two_edges():
    """买入区间一次两条：下沿 touch/minute、上沿 cross_above/minute；幂等。"""
    pairs = alerts.create_buy_zone_rules(code="600519", name="贵州茅台",
                                         lo=1500.0, hi=1530.0, note="回踩区间",
                                         trade_date=DAY)
    assert [p[1] for p in pairs] == [True, True]
    low, high = pairs[0][0], pairs[1][0]
    assert low["line"] == "buy_zone" and low["direction"] == "touch"
    assert low["confirm"] == "minute" and low["price_level"] == 1500.0
    assert "买入区间下沿" in low["note"] and "回踩区间" in low["note"]
    assert high["direction"] == "cross_above" and high["price_level"] == 1530.0
    assert "买入区间上沿" in high["note"]

    again = alerts.create_buy_zone_rules(code="600519", lo=1500.0, hi=1530.0,
                                         trade_date=DAY)
    assert [p[1] for p in again] == [False, False]          # 同键幂等
    assert [p[0]["id"] for p in again] == [low["id"], high["id"]]


def test_create_buy_zone_rules_rejects_bad_range():
    for lo, hi in ((0, 10), (10, 0), (11, 10), (None, 10)):
        with pytest.raises(alerts.RuleError):
            alerts.create_buy_zone_rules(code="600519", lo=lo, hi=hi, trade_date=DAY)


def test_recurring_false_rules_not_cloned():
    """仅当日（recurring=0）规则次日不重挂；PATCH 可切换有效期。"""
    rid_keep = _add_rule(line="custom", source="manual", trade_date=PREV,
                         level=1500.0, direction="break_below")
    rid_today = _add_rule(line="custom", source="manual", trade_date=PREV,
                          level=1600.0, direction="break_below")
    with db.get_conn() as conn:      # PREV 里一条仅当日
        conn.execute("UPDATE alert_rules SET recurring=0 WHERE id=?", (rid_today,))

    assert alerts.clone_manual_rules(DAY) == 1              # 只克隆长期那条
    levels = [r["price_level"] for r in alerts.get_rules(DAY)]
    assert 1500.0 in levels and 1600.0 not in levels

    # PATCH 切换：把长期改成仅当日（不存在的 DAY+ 规则改字段仍 404）
    updated = alerts.update_manual_rule(rid_keep, recurring=False)
    assert updated["recurring"] == 0
    with pytest.raises(alerts.RuleError):
        alerts.update_manual_rule(rid_keep, recurring="yes")


def test_journal_rule_can_be_muted_for_the_day():
    """journal 规则仅允许 status（当日静音/恢复）：引擎取 armed/watching，
    静音即停评；其余字段仍 403；fired 不可切。"""
    jid = _add_rule(source="journal", line="s2", level=6.88, trade_date=DAY)
    muted = alerts.update_manual_rule(jid, status="paused", user_id=1)
    assert muted["status"] == "paused"
    resumed = alerts.update_manual_rule(jid, status="armed", user_id=1)
    assert resumed["status"] == "armed"

    for fields in ({"tolerance": 0.01}, {"note": "x"}, {"price_level": 7.0},
                   {"direction": "touch"}, {"recurring": False},
                   {"status": "paused", "note": "x"}):     # 混入其他字段也 403
        with pytest.raises(alerts.RuleError) as ei:
            alerts.update_manual_rule(jid, user_id=1, **fields)
        assert ei.value.status_code == 403

    with db.get_conn() as conn:
        conn.execute("UPDATE alert_rules SET status='fired' WHERE id=?", (jid,))
    with pytest.raises(alerts.RuleError):
        alerts.update_manual_rule(jid, status="paused", user_id=1)


def test_patch_direction_only_for_custom_rules():
    """custom 可改方向（confirm 重推导）；线型线/pct/buy_zone 方向是语义本身 → 400。"""
    rid = _add_rule(line="custom", direction="break_below", source="manual",
                    level=1500.0, confirm="tick", trade_date=DAY)
    updated = alerts.update_manual_rule(rid, direction="cross_above")
    assert updated["direction"] == "cross_above"
    assert updated["confirm"] == "minute"                  # 随方向重推导

    rid_line = _add_rule(line="s2", source="manual", trade_date=DAY)
    with pytest.raises(alerts.RuleError):
        alerts.update_manual_rule(rid_line, direction="touch")
    rid_pct = _add_rule(line="pct", direction="break_below", source="manual",
                        level=3.0, trade_date=DAY)
    with pytest.raises(alerts.RuleError):
        alerts.update_manual_rule(rid_pct, direction="cross_above")
    with pytest.raises(alerts.RuleError):                  # 非法方向值
        alerts.update_manual_rule(rid, direction="sideways")
